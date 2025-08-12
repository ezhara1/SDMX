# SDMX Vector Extraction and Visualization - Complete Requirements

## Overview
A comprehensive Python-based web application for browsing, extracting, and visualizing Statistics Canada SDMX vector data. The system provides a modern card-deck UI with drag-and-drop functionality for multi-vector time series plotting.

## Core Features

### 1. Product Discovery and Search
- **Product Catalog**: Browse all Statistics Canada datasets (products/cubes) from the official catalog
- **Search Functionality**: Real-time search by product title or ID
- **Product Cards**: Visual card-based layout showing:
  - Product title (truncated with line-clamp)
  - Product ID (monospace font)
  - Last issue date
  - Hover effects with color transitions
- **Auto-load**: Initial product list loads on page load

### 2. Vector Enumeration and Discovery
- **Exhaustive Vector Extraction**: Automatically discover ALL vectors for any product using DSD-driven enumeration
- **Smart Enumeration**: Uses Data Structure Definition (DSD) to:
  - Parse dimension hierarchy and order
  - Extract actual codelist values (not generic placeholders)
  - Generate valid series keys via Cartesian product of dimension codes
- **Vector Metadata**: Each vector includes:
  - Vector ID (Statistics Canada's unique identifier)
  - Human-readable name built from dimension labels
  - Dimension breakdown (geography, measure, classification, etc.)
- **Performance Controls**:
  - Configurable max combinations limit (default 50,000)
  - Exhaustive enumeration toggle
  - Progress indication during large extractions

### 3. Interactive Vector Management
- **Vector Chips**: Draggable chips showing vector ID and name
- **Filter and Sort**: Real-time filtering by vector ID or name
- **Sort Toggle**: Switch between sorting by name or ID
- **Click-to-Plot**: Instant plotting via chip click
- **Drag-and-Drop**: Drag chips to chart area for plotting

### 4. Advanced Time Series Visualization
- **Multi-Vector Plotting**: Plot multiple vectors simultaneously on the same chart
- **Flexible Data Retrieval**:
  - Latest N periods (configurable, default 24)
  - Full series (set N=0)
  - Date range filtering (start/end periods)
  - First/Last N observations
- **Rich Chart Features**:
  - Interactive Vega-Lite charts
  - Series legends with product/vector metadata
  - Detailed tooltips showing date, value, product ID, vector ID, and name
  - Zoom and pan capabilities
  - Professional styling with proper axis labels
- **Chart Management**:
  - Additive plotting (accumulate multiple vectors)
  - Deduplication by vector ID and date
  - Clear chart functionality
  - Visual feedback on data loading

### 5. Modern UI/UX Design
- **Three-Pane Layout**:
  - Left: Searchable product card deck
  - Center: Glassmorphism chart area with drop zone
  - Right: Vector management dock
- **Glassmorphism Design**: Translucent backgrounds with backdrop blur
- **Tailwind CSS**: Modern utility-first styling
- **Responsive Design**: Works across different screen sizes
- **Accessibility**: Proper ARIA labels and keyboard navigation
- **Visual Feedback**: Hover states, transitions, and loading indicators

## Technical Architecture

### Backend (Flask Python)

#### API Endpoints

**GET /api/cubes**
- **Purpose**: Retrieve and filter Statistics Canada product catalog
- **Parameters**: 
  - `q` (optional): Search query for filtering by title
- **Data Source**: `https://www150.statcan.gc.ca/t1/wds/rest/getAllCubesListLite`
- **Response**: Array of products with `product_id`, `title`, `issue`, `last_issue`
- **Processing**: Normalizes field names and extracts issue dates

**GET /api/vectors**
- **Purpose**: Enumerate all vectors for a given product using exhaustive DSD-driven extraction
- **Parameters**:
  - `product_id` (required): Statistics Canada product/dataset ID
  - `exhaustive` (default: true): Enable comprehensive vector enumeration
  - `max_combos` (default: 0=auto): Limit on dimension combinations to prevent explosion
- **Logic Flow**:
  1. Fetch DSD from `{BASE}/structure/Data_Structure_DF_{product_id}`
  2. Parse XML to extract series dimensions and codelist references
  3. Resolve codelists to get actual code IDs and labels
  4. Generate all valid series keys via Cartesian product of dimension codes
  5. For each key, query `{BASE}/data/DF_{product_id}/{key}` to get series data
  6. Extract VECTOR_ID from series attributes in SDMX XML response
  7. Build human-readable vector names from dimension labels
  8. Deduplicate and return vector list
- **Response**: Array of vectors with `vector_id`, `vector_name`, `dims`

**GET /api/vector_series**
- **Purpose**: Retrieve time series data for a specific vector
- **Parameters**:
  - `vector_id` (required): Statistics Canada vector identifier
  - `latest_n` (optional): Number of most recent periods to retrieve
  - `start`, `end` (optional): Date range filters
  - `first_n`, `last_n` (optional): Observation count limits
- **Data Sources**:
  - Latest N: `POST https://www150.statcan.gc.ca/t1/wds/rest/getDataFromVectorsAndLatestNPeriods`
  - Full series: `GET {BASE}/vector/v{vector_id}`
- **Response**: `{ vector_id, series: [{date, value}], meta }`
- **Processing**: Normalizes different JSON response formats from Statistics Canada

#### Core Logic Components

**DSD Parsing (`parse_dsd_codelists`)**
- Parses SDMX Data Structure Definition XML
- Extracts series-level dimensions in correct order
- Resolves codelist references to actual code IDs and labels
- Handles XML namespaces and XPath queries

**Vector Enumeration (`build_vector_records`)**
- Orchestrates the complete vector discovery process
- Generates valid series keys using actual dimension codes
- Fetches and parses SDMX data responses
- Builds comprehensive vector metadata

**Series Data Normalization**
- Handles multiple Statistics Canada JSON response formats
- Extracts date/value pairs with proper type conversion
- Filters invalid or missing data points

### Frontend (Vanilla JavaScript + Tailwind CSS)

#### State Management
- `selectedProductId`: Currently selected product
- `vectorsCache`: Cached vector list for current product
- `currentChartRows`: Accumulated chart data for multi-vector plotting

#### UI Components

**Product Cards (`renderProductCards`)**
- Renders searchable card deck from product data
- Implements click handlers for product selection
- Provides visual feedback and hover states

**Vector Chips (`renderVectorChips`)**
- Creates draggable vector chips with metadata
- Implements drag-and-drop data transfer
- Provides click-to-plot shortcuts

**Drop Zone (`setupDropZone`)**
- Handles drag-over visual feedback
- Processes dropped vector data
- Triggers chart updates with animation

**Chart Rendering (`renderChart`)**
- Builds Vega-Lite specifications for multi-series plotting
- Configures legends, tooltips, and axis labels
- Handles empty states and error conditions

#### Data Flow
1. User searches and selects product → `selectProduct()`
2. User clicks "Load" → `loadVectors()` → `/api/vectors`
3. User drags/clicks vector chip → `plotVectors()` → `/api/vector_series`
4. Chart updates with new data → `renderChart()` with Vega-Lite

## Data Sources and APIs

### Statistics Canada SDMX Endpoints
- **Base URL**: `https://www150.statcan.gc.ca/t1/wds/sdmx/statcan/rest`
- **Catalog**: `https://www150.statcan.gc.ca/t1/wds/rest/getAllCubesListLite`
- **Structure**: `{BASE}/structure/Data_Structure_DF_{product_id}`
- **Data**: `{BASE}/data/DF_{product_id}/{series_key}`
- **Vector**: `{BASE}/vector/v{vector_id}`
- **Batch Latest**: `https://www150.statcan.gc.ca/t1/wds/rest/getDataFromVectorsAndLatestNPeriods`

### Data Formats
- **SDMX XML**: Structure definitions and data responses
- **JSON**: Vector time series and catalog data
- **REST**: Standard HTTP GET/POST with query parameters

## Vector ID Extraction Logic

### The Challenge
Statistics Canada organizes data in a hierarchical structure where:
- **Products** (datasets) contain multiple data series
- Each **series** is identified by a unique **Vector ID**
- Series are organized by **dimensions** (geography, time, measure, etc.)
- The mapping from product → vector IDs is not directly available

### The Solution: DSD-Driven Enumeration

#### Step 1: Fetch Data Structure Definition (DSD)
```
GET {BASE}/structure/Data_Structure_DF_{product_id}
```
- Returns SDMX XML describing the dataset structure
- Contains dimension definitions and codelist references
- Specifies the order and hierarchy of dimensions

#### Step 2: Parse Dimensions and Codelists
- Extract series-level dimensions from DSD XML using XPath
- Resolve codelist references to get actual code IDs and labels
- Example: Geography dimension → codes like "1", "2", "10" with labels "Canada", "Newfoundland", "Prince Edward Island"

#### Step 3: Generate Valid Series Keys
- Create Cartesian product of all dimension code combinations
- Respect dimension order specified in DSD
- Example: If dimensions are [Geography, Measure], generate keys like "1.CPI", "2.CPI", "10.CPI"

#### Step 4: Query Each Series
```
GET {BASE}/data/DF_{product_id}/{series_key}
```
- Returns SDMX XML with series data and attributes
- Extract VECTOR_ID from series attributes
- Build human-readable name from dimension labels

#### Step 5: Deduplicate and Return
- Collect all unique vector IDs
- Associate each with metadata (name, dimensions)
- Return comprehensive vector list

### Why This Works
- **Comprehensive**: Finds ALL vectors, not just popular ones
- **Accurate**: Uses actual dimension codes, not guesses
- **Scalable**: Respects max combinations limit
- **Robust**: Handles various SDMX response formats

## Dependencies

### Backend
```
Flask==2.3.3
requests==2.31.0
lxml==4.9.3
```

### Frontend
- **Tailwind CSS**: Via CDN for styling
- **Vega-Lite**: Via CDN for charting
- **Vanilla JavaScript**: No framework dependencies

## Performance Considerations

### Backend Optimizations
- **Timeout Controls**: 60-second timeouts for external API calls
- **Combination Limits**: Configurable max combinations to prevent explosion
- **Error Handling**: Graceful degradation on API failures
- **Response Caching**: In-memory caching of DSD and vector data

### Frontend Optimizations
- **Lazy Loading**: Vector chips rendered only when needed
- **Debounced Search**: Prevents excessive API calls during typing
- **Efficient Rendering**: Minimal DOM manipulation with helper functions
- **Progressive Enhancement**: Works without JavaScript for basic functionality

## Security and Reliability

### Data Validation
- Input sanitization for all user parameters
- Type checking and bounds validation
- Graceful handling of malformed API responses

### Error Handling
- Comprehensive try-catch blocks
- User-friendly error messages
- Fallback behaviors for API failures

### Rate Limiting Considerations
- Respectful API usage with timeouts
- Combination limits to prevent abuse
- Progressive loading for large datasets

## Future Enhancements

### Potential Features
- **Sparkline Previews**: Mini charts on product cards
- **Data Export**: CSV/JSON download of chart data
- **Saved Configurations**: Bookmark vector combinations
- **Advanced Filtering**: Date ranges, value thresholds
- **Comparison Tools**: Side-by-side vector analysis
- **Mobile Optimization**: Touch-friendly interactions

### Technical Improvements
- **Caching Layer**: Redis for persistent caching
- **Database Storage**: Vector metadata persistence
- **API Rate Limiting**: Implement proper throttling
- **Unit Testing**: Comprehensive test coverage
- **Docker Deployment**: Containerized deployment

## Conclusion

This application provides a comprehensive solution for Statistics Canada SDMX data exploration, combining robust backend vector enumeration with an intuitive drag-and-drop interface. The DSD-driven approach ensures complete vector discovery while the modern UI makes complex data accessible to users of all technical levels.
