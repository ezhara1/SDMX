#!/usr/bin/env python3
import argparse
import csv
import json
import re
import sys
from typing import Dict, Iterable, List, Optional, Set, Tuple

import requests
from urllib.parse import quote
from xml.etree import ElementTree as ET
try:
    from lxml import etree as LET  # Optional, used for rich DSD parsing
except Exception:
    LET = None

BASE = "https://www150.statcan.gc.ca/t1/wds/sdmx/statcan/rest"
HEADERS_JSON = {"Accept": "application/vnd.sdmx.data+json;version=1.0.0-wd"}
# XML headers tuned per StatCan guide examples
HEADERS_XML_GENERIC = {"Accept": "application/vnd.sdmx.genericdata+xml;version=2.1"}
HEADERS_XML_STRUCTSPEC = {"Accept": "application/vnd.sdmx.structurespecificdata+xml;version=2.1"}
HEADERS_XML_PLAIN = {"Accept": "application/xml"}


def normalize_product_id(pid: str) -> str:
    pid = pid.strip()
    if pid.upper().startswith("DF_"):
        return pid
    # keep any non-digit chars but if it's purely digits, zero-pad to 8 (StatCan tables are 8 digits)
    if pid.isdigit() and len(pid) < 8:
        pid = pid.zfill(8)
    return f"DF_{pid}"


def get_series_dimensions(product_id: str, timeout: int = 30) -> Optional[List[str]]:
    """Return the list of series-level dimension concept IDs (excluding TIME_PERIOD) from the DSD.

    Example for DF_21100009: ["Geography", "North_American_Industry_Classification_System_NAICS", "Summary_statistics"]
    """
    # Example: /rest/structure/Data_Structure_17100005
    cleaned = product_id
    if cleaned.upper().startswith("DF_"):
        cleaned = cleaned[3:]
    url = f"{BASE}/structure/Data_Structure_{cleaned}"
    try:
        resp = requests.get(url, headers=HEADERS_XML_PLAIN, timeout=timeout)
        resp.raise_for_status()
    except Exception as e:
        return None
    try:
        # Parse XML and gather Dimension elements except TIME_PERIOD (obs-level)
        root = ET.fromstring(resp.content)
        dims: List[str] = []
        for dim in root.iter():
            if dim.tag.endswith('Dimension'):
                concept_ref = None
                # ConceptIdentity -> Ref/@id
                for child in dim.iter():
                    if child.tag.endswith('ConceptIdentity'):
                        for cc in child.iter():
                            if cc.tag.endswith('Ref'):
                                concept_ref = cc.attrib.get('id') or cc.attrib.get('ref')
                                break
                    if concept_ref:
                        break
                if concept_ref is None:
                    concept_ref = dim.attrib.get('conceptRef')
                # Exclude TIME_PERIOD and common attribute-like items
                if (concept_ref or '').upper() in {
                    'TIME_PERIOD', 'UOM', 'DGUID', 'SCALAR_FACTOR', 'VECTOR_ID', 'NB_DECIMAL', 'TERMINATED', 'SYMBOL', 'STATUS_CAN', 'SECURITY_LEVEL'
                }:
                    continue
                if concept_ref:
                    dims.append(concept_ref)
        # De-duplicate while preserving order
        seen: Set[str] = set()
        ordered = []
        for d in dims:
            if d not in seen:
                seen.add(d)
                ordered.append(d)
        return ordered or None
    except Exception:
        return None


def get_series_dimension_count(product_id: str, timeout: int = 30) -> Optional[int]:
    """Return count of series-level dimensions using Data Structure definition."""
    dims = get_series_dimensions(product_id, timeout=timeout)
    return len(dims) if dims else None


def get_dimensions_info(product_id: str, timeout: int = 30) -> Optional[List[Tuple[str, str, str, Optional[int], Optional[Tuple[str, str, str]]]]]:
    """Return detailed dimension info using lxml XPath: (position, id, type, members_count, (agency,id,version)).

    Requires lxml. Returns None if lxml not available or parsing fails.
    """
    if LET is None:
        return None
    cleaned = product_id
    if cleaned.upper().startswith("DF_"):
        cleaned = cleaned[3:]
    url = f"{BASE}/structure/Data_Structure_{cleaned}"
    resp = requests.get(url, headers=HEADERS_XML_PLAIN, timeout=timeout)
    resp.raise_for_status()
    root = LET.fromstring(resp.content)
    NS = {
        "mes": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message",
        "str": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/structure",
        "com": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common",
    }
    # Build codelist index
    codelists = {}
    for cl in root.xpath(".//str:Codelists/str:Codelist", namespaces=NS):
        key = (cl.get("agencyID"), cl.get("id"), cl.get("version"))
        codelists[key] = cl

    def count_codes_in_codelist(ref_el):
        agency = ref_el.get("agencyID")
        cid = ref_el.get("id")
        ver = ref_el.get("version")
        cl = codelists.get((agency, cid, ver))
        if cl is None:
            return None, (agency, cid, ver)
        count = len(cl.xpath("./str:Code", namespaces=NS))
        return count, (agency, cid, ver)

    dims = root.xpath(
        ".//str:DataStructures/str:DataStructure/str:DataStructureComponents/str:DimensionList/*",
        namespaces=NS,
    )
    rows = []
    for d in dims:
        dim_type = LET.QName(d).localname
        dim_id = d.get("id")
        # Find LocalRepresentation/Enumeration/*:Ref regardless of namespace
        ref = d.xpath(".//str:LocalRepresentation/str:Enumeration/*[local-name()='Ref']", namespaces=NS)
        if ref:
            cnt, ref_key = count_codes_in_codelist(ref[0])
            rows.append((d.get("position"), dim_id, dim_type, cnt, ref_key))
        else:
            rows.append((d.get("position"), dim_id, dim_type, None, None))
    # sort by position if present
    def _pos_key(r):
        try:
            return int(r[0]) if r[0] is not None else 999
        except Exception:
            return 999
    rows.sort(key=_pos_key)
    return rows


def _enumerate_by_codelists(product_id: str, params: Dict[str, str], timeout: int, max_combos: int = 50000) -> Set[str]:
    """Enumerate vectors by iterating over all dimension code indices using DSD codelist sizes.

    Uses numeric codes '1', '2', ... per dimension (as observed in StatCan series keys) and
    queries the XML cube endpoint per full key. Returns aggregated VECTOR_IDs.
    """
    vectors: Set[str] = set()
    rows = get_dimensions_info(product_id, timeout=timeout)
    if not rows:
        return vectors
    # Build list of member counts in series order, excluding TimeDimension
    counts: List[int] = []
    for pos, did, dtype, cnt, refkey in rows:
        if (dtype or '').lower() == 'timedimension':
            continue
        if cnt is None or cnt <= 0:
            # Fall back to small range to avoid infinite loops
            counts.append(1)
        else:
            counts.append(int(cnt))
    if not counts:
        return vectors
    # Guard against explosion
    total_est = 1
    for c in counts:
        total_est *= max(c, 1)
        if total_est > max_combos:
            break
    # Depth-first iteration with early stop if exceeding max_combos
    produced = 0
    def dfs(idx: int, parts: List[str]):
        nonlocal produced
        if produced >= max_combos:
            return
        if idx == len(counts):
            key = '.'.join(parts)
            try:
                xml_resp = _fetch_data_xml(normalize_product_id(product_id), key, params, timeout)
                xml_vectors = _parse_vectors_from_xml(xml_resp.content)
                if xml_vectors:
                    vectors.update(xml_vectors)
            except Exception:
                pass
            produced += 1
            return
        for i in range(1, counts[idx] + 1):
            parts.append(str(i))
            dfs(idx + 1, parts)
            parts.pop()
            if produced >= max_combos:
                break
    dfs(0, [])
    return vectors


def build_wildcard_key(series_dim_count: int) -> str:
    # For N series dimensions, the key is N values joined by '.', with empty values to wildcard.
    # Example: N=3 -> '..' (i.e., '' + '.' + '' + '.' + '')
    if series_dim_count <= 0:
        return ''
    return '.'.join([''] * series_dim_count)


def _encode_series_key(key: str) -> str:
    """Encode the series key path segment.

    - Pure wildcard keys like '..', '...', leading/trailing dots can be normalized by servers.
      For those, percent-encode to preserve literal dots.
    - For normal keys like '1.1.1', keep as-is (dots are significant separators and shouldn't be encoded).
    """
    if key == '' or '..' in key or key.startswith('.') or key.endswith('.'):
        return quote(key, safe='')
    return key


def _fetch_data_json(flow: str, key: str, params: Dict[str, str], timeout: int) -> requests.Response:
    """Low-level fetch for the cube data endpoint returning JSON.

    IMPORTANT: key may contain ".." which some HTTP stacks normalize as parent-dir.
    We percent-encode the key segment so the server receives the literal dots.
    """
    # Encode only when necessary (wildcards)
    key_seg = _encode_series_key(key)
    url = f"{BASE}/data/{flow}/{key_seg}"
    resp = requests.get(url, headers=HEADERS_JSON, params=params, timeout=timeout)
    resp.raise_for_status()
    return resp

def _fetch_data_xml(flow: str, key: str, params: Dict[str, str], timeout: int) -> requests.Response:
    # Encode key only when necessary to preserve wildcards
    key_seg = _encode_series_key(key)
    url = f"{BASE}/data/{flow}/{key_seg}"
    # Try structured XML variants first, then plain XML
    last_exc: Optional[Exception] = None
    for hdr in (HEADERS_XML_STRUCTSPEC, HEADERS_XML_GENERIC, HEADERS_XML_PLAIN):
        try:
            resp = requests.get(url, headers=hdr, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp
        except Exception as e:
            last_exc = e
            continue
    # If all failed, raise last exception
    if last_exc:
        raise last_exc
    raise RuntimeError("XML fetch failed without exception")

def _parse_vectors_from_xml(xml_bytes: bytes) -> Set[str]:
    """Parse VECTOR_ID values from SDMX GenericData/StructureSpecificData XML."""
    vectors: Set[str] = set()
    try:
        root = ET.fromstring(xml_bytes)
    except Exception:
        return vectors
    # Namespaces commonly used
    # We'll search generically by tag endings to avoid brittle ns maps
    for series in root.iter():
        if series.tag.endswith('Series'):
            # Look for child Attributes then Value with id="VECTOR_ID"
            for child in series:
                if child.tag.endswith('Attributes') or child.tag.endswith('AttributesType'):
                    for val in child:
                        if val.tag.endswith('Value') and (val.attrib.get('id') or '').upper() == 'VECTOR_ID':
                            vid = val.attrib.get('value') or ''
                            if vid:
                                vectors.add(str(vid))
                # StructureSpecificData may have attributes directly on Series (VECTOR_ID as attribute)
            # Also check attributes on the Series element itself
            vid_attr = series.attrib.get('VECTOR_ID')
            if vid_attr:
                vectors.add(str(vid_attr))
    return vectors


def fetch_vectors_for_product(
    pid: str,
    start: Optional[str],
    end: Optional[str],
    first_n: Optional[int],
    last_n: Optional[int],
    timeout: int = 60,
    enumerate_all: bool = False,
    series_key: Optional[str] = None,
    probe_dims: bool = False,
    exhaustive: bool = False,
    max_combos: int = 50000,
) -> Tuple[Set[str], Dict[str, dict]]:
    """Return set of VECTOR_IDs and the raw SDMX JSON (structure) parts for potential downstream use.

    Strategy:
    - Determine series dimension count from DSD
    - Query the cube data endpoint with wildcard key, request minimal observations (lastNObservations=1) in JSON
    - Parse series attributes VECTOR_ID across returned series
    """
    flow = normalize_product_id(pid)
    dim_count = get_series_dimension_count(flow)
    if dim_count is None:
        # fallback to 3 dims as a common case (e.g., Geography.Sex.Age)
        dim_count = 3
    key = build_wildcard_key(dim_count)
    params: Dict[str, str] = {}
    if start:
        params['startPeriod'] = start
    if end:
        params['endPeriod'] = end
    if first_n is not None:
        params['firstNObservations'] = str(first_n)
    elif last_n is not None:
        params['lastNObservations'] = str(last_n)
    else:
        # Keep it small to reduce payload
        params['lastNObservations'] = '1'
    # Do not force 'detail'; default response includes series attributes needed for VECTOR_ID

    # If enumerate_all, prefer wildcard keys and XML to list all series VECTOR_IDs.
    if enumerate_all:
        vectors_all: Set[str] = set()
        # If exhaustive requested and lxml available, iterate all dimension codes
        if exhaustive:
            try:
                ex_vectors = _enumerate_by_codelists(pid, params, timeout, max_combos=max_combos)
                if ex_vectors:
                    vectors_all.update(ex_vectors)
                    return vectors_all, {}
            except Exception:
                pass
        # If probe-dims requested (no explicit key), iterate by DSD counts too
        if probe_dims and series_key is None:
            try:
                pr_vectors = _enumerate_by_codelists(pid, params, timeout, max_combos=max_combos)
                if pr_vectors:
                    vectors_all.update(pr_vectors)
                    return vectors_all, {}
            except Exception:
                pass
        # If user specified a series key, try it directly
        if series_key is not None:
            try:
                xml_resp = _fetch_data_xml(flow, series_key, params, timeout)
                xml_vectors = _parse_vectors_from_xml(xml_resp.content)
                if xml_vectors:
                    vectors_all.update(xml_vectors)
            except Exception:
                pass
        # Build candidate keys: for lengths 1..10, include '1.1...'(anchored) and pure wildcard of that length
        candidates: List[str] = []
        for k_len in range(1, 11):
            candidates.append('.'.join(['1'] * k_len))
            candidates.append(build_wildcard_key(k_len))
        # Prefer inferred dim length first if known
        if dim_count and 1 <= dim_count <= 10:
            preferred = ['.'.join(['1'] * dim_count), build_wildcard_key(dim_count)]
            # Move preferred to front
            ordered: List[str] = []
            seen: Set[str] = set()
            for c in preferred + candidates:
                if c not in seen:
                    seen.add(c)
                    ordered.append(c)
            candidates = ordered

        # Deduplicate
        seen_keys: Set[str] = set()
        candidates = [c for c in candidates if not (c in seen_keys or seen_keys.add(c))]

        for cand_key in candidates:
            try:
                xml_resp = _fetch_data_xml(flow, cand_key, params, timeout)
                xml_vectors = _parse_vectors_from_xml(xml_resp.content)
                if xml_vectors:
                    vectors_all.update(xml_vectors)
                    if not probe_dims:
                        # Stop on first successful dimension length unless probing all dims
                        break
            except Exception:
                continue
        return vectors_all, {}

    # Try initial request; if it fails with 404/400, probe different key lengths (1..8) and common anchors (e.g., '1.1.1').
    tried_keys: List[str] = []
    last_error: Optional[Exception] = None
    resp = None
    for k_len in [dim_count] + [i for i in range(1, 9) if i != dim_count]:
        # Candidate keys for this length
        candidates: List[str] = []
        # Full wildcard: '..' etc.
        candidates.append(build_wildcard_key(k_len))
        # Common anchor where each dimension uses code '1': '1.1.1'
        candidates.append('.'.join(['1'] * k_len))
        # De-duplicate while preserving order
        seen: Set[str] = set()
        deduped: List[str] = []
        for c in candidates:
            if c not in seen:
                seen.add(c)
                deduped.append(c)
        for key in deduped:
            if key in tried_keys:
                continue
            tried_keys.append(key)
            try:
                resp = _fetch_data_json(flow, key, params, timeout)
                break
            except requests.HTTPError as e:
                last_error = e
                # Content negotiation: fall back to XML
                if e.response is not None and e.response.status_code == 406:
                    try:
                        # XML must include series attributes to expose VECTOR_ID; avoid serieskeysonly
                        xml_params = dict(params)
                        xml_resp = _fetch_data_xml(flow, key, xml_params, timeout)
                        xml_vectors = _parse_vectors_from_xml(xml_resp.content)
                        if xml_vectors:
                            return xml_vectors, {}
                    except Exception as xe:
                        last_error = xe
                        # continue to next candidate key
                    continue
                # For 400/404 keep probing; for others stop
                if e.response is None or e.response.status_code not in (400, 404):
                    break
            except Exception as e:
                last_error = e
                break
        if resp is not None:
            break
    if resp is None:
        # Construct best-effort URL preview for message
        example_url = f"{BASE}/data/{flow}/{tried_keys[-1] if tried_keys else ''}"
        raise RuntimeError(
            f"Failed fetching data for product {pid} (flow {flow}). Tried wildcard keys: "
            f"{', '.join([repr(k) for k in tried_keys])}. Last error: {last_error}\n"
            f"Example URL: {example_url} with params {params}"
        )

    data = resp.json()
    vectors: Set[str] = set()

    # The SDMX JSON has 'structure' with attributes definitions, which often include VECTOR_ID values seen in dataset
    try:
        attrs = data.get('structure', {}).get('attributes', {}).get('series', [])
        for attr in attrs:
            if str(attr.get('id')).upper() == 'VECTOR_ID':
                for v in attr.get('values', []) or []:
                    vid = str(v.get('id') or v.get('name') or '').strip()
                    if vid:
                        # Vector IDs in examples are like '466670'; sometimes prefixed with 'v' elsewhere; keep numeric
                        vectors.add(vid)
                break
    except Exception:
        pass

    # Fallback: parse dataset series attributes from indices mapping
    if not vectors:
        try:
            series_map: Dict[str, dict] = data.get('dataSets', [{}])[0].get('series', {})
            series_attrs_defs = data.get('structure', {}).get('attributes', {}).get('series', [])
            # Build index->attribute id map
            idx_to_attr: Dict[int, str] = {}
            for i, a in enumerate(series_attrs_defs):
                idx_to_attr[i] = str(a.get('id'))
            for s_key, s_val in series_map.items():
                attrs_arr = s_val.get('attributes') or []
                for idx, value_index in enumerate(attrs_arr):
                    attr_id = idx_to_attr.get(idx)
                    if (attr_id or '').upper() == 'VECTOR_ID':
                        # Find the corresponding value by index from attributes defs
                        vector_vals = series_attrs_defs[idx].get('values', [])
                        if value_index is not None and 0 <= int(value_index) < len(vector_vals):
                            vid = str(vector_vals[int(value_index)].get('id') or vector_vals[int(value_index)].get('name') or '').strip()
                            if vid:
                                vectors.add(vid)
        except Exception:
            pass

    # If still empty, try XML directly for the same last key we successfully used
    if not vectors:
        try:
            # Attempt XML fetch with same parameters to extract VECTOR_IDs
            xml_resp = _fetch_data_xml(flow, key, params, timeout)
            xml_vectors = _parse_vectors_from_xml(xml_resp.content)
            if xml_vectors:
                vectors.update(xml_vectors)
        except Exception:
            pass

    return vectors, data


def fetch_vector_series(vector_id: str, start: Optional[str], end: Optional[str], first_n: Optional[int], last_n: Optional[int], timeout: int = 60) -> dict:
    # Vector endpoint: /rest/vector/v{VECTOR_ID}
    vid = str(vector_id).lstrip('vV')
    url = f"{BASE}/vector/v{vid}"
    params = {}
    if start:
        params['startPeriod'] = start
    if end:
        params['endPeriod'] = end
    if first_n is not None:
        params['firstNObservations'] = str(first_n)
    if last_n is not None:
        params['lastNObservations'] = str(last_n)
    resp = requests.get(url, headers=HEADERS_JSON, params=params, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Extract StatCan SDMX vector IDs from product (table) IDs and optionally fetch their series data.")
    p.add_argument('product_ids', nargs='+', help="Product (table) IDs, e.g. 17100005 or DF_17100005")
    p.add_argument('--start', dest='start', help="startPeriod (ISO 8601, e.g., 2018 or 2018-01)")
    p.add_argument('--end', dest='end', help="endPeriod (ISO 8601)")
    p.add_argument('--first', dest='first_n', type=int, help="firstNObservations")
    p.add_argument('--last', dest='last_n', type=int, help="lastNObservations")
    p.add_argument('--timeout', type=int, default=60)
    p.add_argument('--all', dest='enumerate_all', action='store_true', help="Enumerate all vectors in the dataset (uses wildcard series keys).")
    p.add_argument('--key', dest='series_key', help="Optional explicit series key to use (e.g., '..', '1..', '1.1.1') when enumerating.")
    p.add_argument('--probe-dims', action='store_true', help="When used with --all, try anchored keys '1', '1.1', ..., up to 10 dimensions and aggregate results.")
    p.add_argument('--exhaustive', action='store_true', help="When used with --all, iterate all dimension code combinations discovered in DSD (may be large).")
    p.add_argument('--max-combos', type=int, default=50000, help="Cap for exhaustive combinations to query (default 50k).")
    p.add_argument('--show-dims', action='store_true', help="Print the series-level dimensions for each dataset and exit.")
    p.add_argument('--dims-info', action='store_true', help="Print detailed dimension info (position, id, type, codelist size) using lxml and exit.")
    p.add_argument('--out', help="Optional output CSV file to write mapping: product_id,vector_id")
    p.add_argument('--fetch-data', action='store_true', help="Also fetch series data per vector and write JSON lines to --data-out")
    p.add_argument('--data-out', help="If --fetch-data, path to write JSONL with objects {product_id, vector_id, data}")

    args = p.parse_args(argv)

    all_rows: List[Tuple[str, str]] = []
    for pid in args.product_ids:
        if args.dims_info:
            rows = get_dimensions_info(pid)
            if rows is None:
                print("lxml not available. Install with: pip install lxml", file=sys.stderr)
            else:
                print(f"{normalize_product_id(pid)}")
                print(f"{'Pos':>3}  {'Dimension':<40} {'Type':<14} {'Members':>8}  Codelist (agency,id,ver)")
                print("-" * 100)
                for pos, did, dtype, cnt, refkey in rows:
                    ref_str = str(refkey) if refkey else "-"
                    cnt_str = str(cnt) if cnt is not None else "(none)"
                    print(f"{(pos or '-'):>3}  {(did or '-'):<40} {dtype:<14} {cnt_str:>8}  {ref_str}")
            continue
        if args.show_dims:
            dims = get_series_dimensions(pid)
            if dims:
                print(f"{normalize_product_id(pid)} dimensions: {', '.join(dims)}")
            else:
                print(f"{normalize_product_id(pid)} dimensions: <unknown>")
            # If only showing dims, skip vector fetch
            continue
        try:
            vectors, _ = fetch_vectors_for_product(
                pid,
                args.start,
                args.end,
                args.first_n,
                args.last_n,
                timeout=args.timeout,
                enumerate_all=args.enumerate_all,
                series_key=args.series_key,
                probe_dims=args.probe_dims,
                exhaustive=args.exhaustive,
                max_combos=args.max_combos,
            )
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            continue
        if not vectors:
            print(f"Warning: No vectors found for product {pid}", file=sys.stderr)
        for vid in sorted(vectors):
            print(f"{pid},{vid}")
            all_rows.append((pid, vid))

        if args.fetch_data and vectors:
            if not args.data_out:
                print("Error: --data-out is required with --fetch-data", file=sys.stderr)
                return 2
            with open(args.data_out, 'a', encoding='utf-8') as f:
                for vid in sorted(vectors):
                    try:
                        data = fetch_vector_series(vid, args.start, args.end, args.first_n, args.last_n, timeout=args.timeout)
                        f.write(json.dumps({"product_id": pid, "vector_id": vid, "data": data}, ensure_ascii=False) + "\n")
                    except Exception as e:
                        print(f"Error fetching vector {vid}: {e}", file=sys.stderr)

    if args.out and all_rows:
        with open(args.out, 'w', newline='', encoding='utf-8') as csvfile:
            w = csv.writer(csvfile)
            w.writerow(["product_id", "vector_id"])
            for row in all_rows:
                w.writerow(row)

    return 0


if __name__ == '__main__':
    sys.exit(main())
