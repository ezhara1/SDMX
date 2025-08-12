from flask import Flask, jsonify, request, render_template
import requests
from lxml import etree as LET
from typing import Dict, List, Tuple, Optional

BASE = "https://www150.statcan.gc.ca/t1/wds/sdmx/statcan/rest"
HEADERS_XML_PLAIN = {"Accept": "application/vnd.sdmx.genericdata+xml;version=2.1,*/*"}
HEADERS_JSON = {"Accept": "application/json"}

app = Flask(__name__)

@app.route("/")
def index():
    return render_template("index.html")

@app.get("/api/cubes")
def api_cubes():
    q = (request.args.get("q") or "").strip().lower()
    url = "https://www150.statcan.gc.ca/t1/wds/rest/getAllCubesListLite"
    try:
        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
        data = resp.json() or []
    except Exception as e:
        return jsonify({"error": str(e)}), 502
    items = []
    for item in data:
        # Be defensive about field names
        pid = item.get("productId") or item.get("product_id") or item.get("cubeId") or item.get("CubeId") or item.get("tableId")
        title = item.get("cubeTitleEn") or item.get("cubeTitle") or item.get("titleEn") or item.get("cubeTitleFR") or ""
        # Start/first issue
        issue = item.get("cubeStartDate") or item.get("cubeReleaseTime") or item.get("releaseTime") or item.get("releaseDate") or ""
        # Last/most recent issue (best-effort across possible field names)
        last_issue = (
            item.get("cubeEndDate")
            or item.get("cubeLastUpdated")
            or item.get("cubeLastUpdate")
            or item.get("cubeLastModified")
            or item.get("cubeLastReleaseTime")
            or item.get("lastReleaseTime")
            or item.get("lastReleaseDate")
            or item.get("cubeReleaseTime")  # fallback
            or ""
        )
        rec = {"product_id": str(pid), "title": str(title), "issue": str(issue), "last_issue": str(last_issue)}
        if q:
            hay = f"{rec['product_id']} {rec['title']} {rec['issue']}".lower()
            if q not in hay:
                continue
        items.append(rec)
    # limit to 200 for UI responsiveness
    return jsonify(items[:200])

# ---------- SDMX utilities ----------

def normalize_product_id(pid: str) -> str:
    pid = str(pid)
    if pid.upper().startswith("DF_"):
        return pid
    if pid.isdigit() and len(pid) < 8:
        pid = pid.zfill(8)
    return f"DF_{pid}"


def fetch_dsd(product_id: str, timeout: int = 60):
    cleaned = product_id
    if cleaned.upper().startswith("DF_"):
        cleaned = cleaned[3:]
    url = f"{BASE}/structure/Data_Structure_{cleaned}"
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    return LET.fromstring(resp.content)


def parse_dsd_codelists(root: LET._Element) -> Tuple[List[Tuple[str, str, Optional[Tuple[str, str, str]]]], Dict[Tuple[str, str, str], Dict[str, str]]]:
    """
    Returns:
    - dims: list of (id, type, codelist_ref) in order from DimensionList (TimeDimension included)
    - codelists: {(agency,id,ver) -> {code_id: code_name}}
    """
    NS = {
        "mes": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message",
        "str": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/structure",
        "com": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common",
    }
    # Build codelists map
    codelists: Dict[Tuple[str, str, str], Dict[str, str]] = {}
    for cl in root.xpath(".//str:Codelists/str:Codelist", namespaces=NS):
        key = (cl.get("agencyID"), cl.get("id"), cl.get("version"))
        code_map: Dict[str, str] = {}
        for c in cl.xpath("./str:Code", namespaces=NS):
            cid = c.get("id")
            # Prefer English name
            name_el = c.xpath("./com:Name[@xml:lang='en']", namespaces={**NS, 'xml': 'http://www.w3.org/XML/1998/namespace'})
            if name_el:
                cname = (name_el[0].text or '').strip()
            else:
                name_any = c.xpath("./com:Name", namespaces=NS)
                cname = (name_any[0].text or '').strip() if name_any else cid
            code_map[str(cid)] = cname
        codelists[key] = code_map

    # Dimensions
    dims: List[Tuple[str, str, Optional[Tuple[str, str, str]]]] = []
    dims_nodes = root.xpath(
        ".//str:DataStructures/str:DataStructure/str:DataStructureComponents/str:DimensionList/*",
        namespaces=NS,
    )
    for d in dims_nodes:
        dtype = LET.QName(d).localname  # Dimension or TimeDimension
        did = d.get("id")
        ref = d.xpath(".//str:LocalRepresentation/str:Enumeration/*[local-name()='Ref']", namespaces=NS)
        ref_key = None
        if ref:
            ref_key = (ref[0].get("agencyID"), ref[0].get("id"), ref[0].get("version"))
        dims.append((did, dtype, ref_key))

    return dims, codelists


def fetch_series_xml(product_id: str, key: str, params: Dict[str, str], timeout: int = 60) -> LET._Element:
    flow = normalize_product_id(product_id)
    key_seg = requests.utils.requote_uri(key) if key else ''
    url = f"{BASE}/data/{flow}/{key_seg}" if key_seg else f"{BASE}/data/{flow}"
    resp = requests.get(url, headers=HEADERS_XML_PLAIN, params=params, timeout=timeout)
    resp.raise_for_status()
    return LET.fromstring(resp.content)


def parse_series_vectors_with_codes(root: LET._Element) -> List[Tuple[str, Dict[str, str]]]:
    """Extract (vector_id, {dim_id: code}) from SDMX XML Series elements."""
    out: List[Tuple[str, Dict[str, str]]] = []
    for series in root.iter():
        if LET.QName(series).localname.endswith('Series'):
            vec_id = None
            code_map: Dict[str, str] = {}
            # Attributes path
            for child in series:
                if LET.QName(child).localname.endswith('Attributes'):
                    for val in child:
                        if LET.QName(val).localname.endswith('Value') and (val.attrib.get('id') or '').upper() == 'VECTOR_ID':
                            vec_id = val.attrib.get('value')
                if LET.QName(child).localname.endswith('SeriesKey'):
                    for v in child:
                        if LET.QName(v).localname.endswith('Value'):
                            did = v.attrib.get('id')
                            c = v.attrib.get('value')
                            if did and c:
                                code_map[did] = c
            # Also check attributes on Series itself
            if vec_id is None:
                vec_id = series.attrib.get('VECTOR_ID')
            if vec_id:
                out.append((str(vec_id), code_map))
    return out


def _collect_records_from_series(series_dims, codelists, series):
    # Map dim id -> codelist map
    dim_to_cl = {}
    for did, dtype, ref in series_dims:
        if ref and ref in codelists:
            dim_to_cl[did] = codelists[ref]
        else:
            dim_to_cl[did] = {}

    records: List[Dict[str, str]] = []
    for vec_id, codes in series:
        parts: List[str] = []
        for did, _, _ in series_dims:
            code = codes.get(did)
            if code is None:
                continue
            label = dim_to_cl.get(did, {}).get(code, code)
            parts.append(label)
        vname = " - ".join(parts) if parts else vec_id
        records.append({"vector_id": vec_id, "vector_name": vname})
    # Deduplicate
    seen = set()
    uniq = []
    for r in records:
        if r["vector_id"] in seen:
            continue
        seen.add(r["vector_id"])
        uniq.append(r)
    return uniq


def build_vector_records(product_id: str, params: Dict[str, str], exhaustive: bool = False, max_combos: int = 50000) -> List[Dict[str, str]]:
    """Return list of {vector_id, vector_name} using DSD and anchored/wildcard keys.

    - Anchored default: build key like '1.1.1' with N parts.
    - If exhaustive is True: iterate all combinations up to max_combos across codelist sizes.
    - If initial anchored key fails, try wildcard '..' form as fallback.
    """
    dsd_root = fetch_dsd(product_id)
    dims, codelists = parse_dsd_codelists(dsd_root)
    series_dims = [d for d in dims if d[1].lower() != 'timedimension']
    N = len(series_dims)
    if N <= 0:
        raise RuntimeError("No series-level dimensions found in DSD")

    # Exhaustive iteration across codelist sizes
    if exhaustive:
        # Build ordered code lists per dimension from DSD codelists
        codes_per_dim: List[List[str]] = []
        for did, _, ref in series_dims:
            if ref and ref in codelists and codelists[ref]:
                codes_per_dim.append(list(codelists[ref].keys()))
            else:
                codes_per_dim.append(['1'])  # minimal fallback
        # Auto compute max if not explicitly capped (0 or None)
        if max_combos is None or max_combos <= 0:
            prod = 1
            for arr in codes_per_dim:
                prod *= max(1, len(arr))
            max_combos = prod
        produced = 0
        all_records: Dict[str, Dict[str, str]] = {}
        def dfs(idx: int, parts: List[str]):
            nonlocal produced
            if produced >= max_combos:
                return
            if idx == len(codes_per_dim):
                key = '.'.join(parts)
                try:
                    xml_root = fetch_series_xml(product_id, key, params, timeout=60)
                    series = parse_series_vectors_with_codes(xml_root)
                    for r in _collect_records_from_series(series_dims, codelists, series):
                        all_records[r["vector_id"]] = r
                except Exception:
                    pass
                produced += 1
                return
            for code in codes_per_dim[idx]:
                parts.append(code)
                dfs(idx + 1, parts)
                parts.pop()
                if produced >= max_combos:
                    break
        dfs(0, [])
        return list(all_records.values())

    # Anchored key built from first available code ID per dimension codelist (e.g., '14.1.4')
    first_codes: List[str] = []
    for did, _, ref in series_dims:
        code_map = codelists.get(ref or (None, None, None), {}) if ref else {}
        if code_map:
            # Preserve XML order: iterate items as inserted
            first_code = next(iter(code_map.keys()))
            first_codes.append(first_code)
        else:
            # Fallback to '1' if no codelist available
            first_codes.append('1')
    anchored = '.'.join(first_codes)
    try:
        xml_root = fetch_series_xml(product_id, anchored, params, timeout=60)
        series = parse_series_vectors_with_codes(xml_root)
        return _collect_records_from_series(series_dims, codelists, series)
    except Exception:
        # Fallback to wildcard '..'
        wildcard = '.'.join([''] * N)
        xml_root = fetch_series_xml(product_id, wildcard, params, timeout=60)
        series = parse_series_vectors_with_codes(xml_root)
        return _collect_records_from_series(series_dims, codelists, series)

    # Build display name combining dimension value names
    # Map dim id -> codelist map
    dim_to_cl = {}
    for did, dtype, ref in series_dims:
        if ref and ref in codelists:
            dim_to_cl[did] = codelists[ref]
        else:
            dim_to_cl[did] = {}

    records: List[Dict[str, str]] = []
    for vec_id, codes in series:
        parts: List[str] = []
        # preserve dimension order
        for did, _, _ in series_dims:
            code = codes.get(did)
            if code is None:
                continue
            label = dim_to_cl.get(did, {}).get(code, code)
            parts.append(label)
        vname = " - ".join(parts) if parts else vec_id
        records.append({"vector_id": vec_id, "vector_name": vname})
    # Deduplicate by vector_id
    seen = set()
    uniq = []
    for r in records:
        if r["vector_id"] in seen:
            continue
        seen.add(r["vector_id"])
        uniq.append(r)
    return uniq

@app.get("/api/vectors")
def api_vectors():
    pid = request.args.get("product_id")
    if not pid:
        return jsonify({"error": "product_id is required"}), 400
    start = request.args.get("start")
    end = request.args.get("end")
    first_n = request.args.get("first_n")
    last_n = request.args.get("last_n")
    params: Dict[str, str] = {}
    if start:
        params["startPeriod"] = start
    if end:
        params["endPeriod"] = end
    if first_n:
        params["firstNObservations"] = first_n
    if last_n:
        params["lastNObservations"] = last_n
    # Default to exhaustive unless explicitly disabled
    ex_param = request.args.get("exhaustive")
    exhaustive = True if ex_param is None else ((ex_param or "").lower() in ("1","true","yes","on"))
    maxc = request.args.get("max_combos")
    maxc_int = int(maxc) if maxc is not None else 0  # 0 => auto-compute from DSD
    try:
        records = build_vector_records(pid, params, exhaustive=exhaustive, max_combos=maxc_int)
        return jsonify(records)
    except Exception as e:
        return jsonify({"error": str(e)}), 502

@app.route("/api/vector_series")
def api_vector_series():
    vid = request.args.get("vector_id")
    if not vid:
        return jsonify({"error": "vector_id required"}), 400
    start = request.args.get("start")
    end = request.args.get("end")
    first_n = request.args.get("first_n")
    last_n = request.args.get("last_n")
    latest_n = request.args.get("latest_n")
    
    # Default to 24 periods if no specific parameters are provided
    if latest_n:
        try:
            ln = int(latest_n)
        except Exception:
            ln = 24
    else:
        ln = 24
    
    # Always try POST API first (preferred method)
    try:
        post_url = "https://www150.statcan.gc.ca/t1/wds/rest/getDataFromVectorsAndLatestNPeriods"
        payload = [{"vectorId": int(vid), "latestN": ln}]
        r = requests.post(post_url, headers={"Accept": "application/json", "Content-Type": "application/json"}, json=payload, timeout=60)
        r.raise_for_status()
        raw = r.json()
        # Expected: [ { status: "SUCCESS", object: { vectorId, vectorDataPoint: [...] } } ]
        node = raw[0] if isinstance(raw, list) and raw else raw
        if isinstance(node, dict) and node.get("status") == "SUCCESS":
            obj = node.get("object", {})
            points = obj.get("vectorDataPoint") or []
            series = []
            for p in points:
                ref = p.get("refPer") or p.get("refPeriod") or p.get("refDate") or p.get("refPerRaw") or p.get("refPerRaw2")
                val = p.get("value")
                try:
                    val = float(val) if val is not None and val != "" else None
                except Exception:
                    val = None
                if ref is not None and val is not None:
                    series.append({"date": str(ref), "value": val})
            meta = {k: v for k, v in obj.items() if k != "vectorDataPoint"}
            return jsonify({"vector_id": str(vid), "series": series, "meta": meta, "method": "POST"})
    except Exception as e:
        print(f"POST API failed for vector {vid}: {e}")
    
    # Fallback to GET API if POST fails or no latest_n
    params: Dict[str, str] = {}
    if start:
        params["startPeriod"] = start
    if end:
        params["endPeriod"] = end
    if first_n:
        params["firstNObservations"] = first_n
    if last_n:
        params["lastNObservations"] = last_n
    url = f"{BASE}/vector/v{vid}"
    try:
        r = requests.get(url, headers=HEADERS_JSON, params=params, timeout=60)
        r.raise_for_status()
        raw = r.json()
        # Normalize possible JSON shapes
        # Cases seen:
        # 1) { vectorDataPoint: [...], seriesDetail: {...} }
        # 2) { object: [{ vectorDataPoint: [...], seriesDetail: {...} }] }
        # 3) [ { vectorDataPoint: [...], seriesDetail: {...} } ]
        js = raw
        if isinstance(js, list):
            js = js[0] if js else {}
        if isinstance(js, dict) and "object" in js:
            obj = js.get("object")
            if isinstance(obj, list) and obj:
                js = obj[0]
            elif isinstance(obj, dict):
                js = obj
        series = []
        points = []
        if isinstance(js, dict):
            points = js.get("vectorDataPoint") or js.get("data") or []
        # Build series
        for p in points or []:
            # ref period fields vary
            ref = (
                p.get("refPer")
                or p.get("refPeriod")
                or p.get("refDate")
                or p.get("ref_Per")
            )
            val = p.get("value")
            try:
                val = float(val) if val is not None and val != "" else None
            except Exception:
                val = None
            if ref is not None and val is not None:
                series.append({"date": str(ref), "value": val})
        meta = {}
        if isinstance(js, dict):
            meta = js.get("seriesDetail") or js.get("series") or {}
        return jsonify({"vector_id": str(vid), "series": series, "meta": meta})
    except Exception as e:
        return jsonify({"error": str(e)}), 502

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8080, debug=True)
