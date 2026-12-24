# Change log

### 0.5.0
- Support [OSW schema 0.4](https://github.com/OpenSidewalks/OpenSidewalks-Schema/pull/27) ([TASK-4779](https://dev.azure.com/TDEI-UW/TDEI/_workitems/edit/4779)). Generated OSW files declare the 0.4 `$schema` and are validated against it. OSW 0.2 and 0.3 datasets are still accepted as input.
- Upgrade `python-osw-validation` to 0.6.0 and pin the same version in `requirements.txt` and `setup.py`. Read enums and numeric limits from the restructured 0.4 dataset schemas.
- Convert cycleways and tracks to edges; bicycle parking, street cabinets, public transport platforms and public transport shelters to points; and public transport shelter areas to polygons.
- Map OSM `amenity=shelter` + `shelter_type=public_transport` to OSW `public_transport=shelter`, and OSM `incline:across` to OSW `cross_slope`, in both directions.
- Keep the side-specific roadside fields (`sidewalk`, `roadside`, `bike_lane`, `paved_shoulder`, `unpaved_shoulder`, `sideslope`) on roadway edges, including `"unknown"` for numeric fields. Values the schema does not allow, and roadside fields on other edges, are preserved under `ext:*`.
- Accept the `chipseal` and `sand` surfaces.
- Keep a valid `foot` value, such as `foot=no`, on footways, steps, pedestrian roads, living streets and pedestrian zones instead of always writing `yes`.
- Preserve out-of-range `width`, `incline` and `step_count` values, and `opening_hours` on woods, under `ext:*` instead of failing the whole conversion.
- Return custom edges, custom zones and standalone nodes to their own datasets on a round trip. OSW → OSM records the source dataset of these features in an internal `_dataset` tag, which is not written to OSW output.
- Keep closed ways that meet no other way as a single closed edge instead of dropping them.
- Keep platforms mapped as ways as custom lines.
- Convert `incline` and `incline:across` values written as a percentage or in degrees, such as `5%`, to a ratio.
- Fix OSW → OSM dropping an `ext:*` value, such as `ext:incline=up` on steps, when another feature in the dataset uses the plain field.
- Fix OSW → OSM losing a dataset when the file name contains another dataset's name, such as `polygons_and_zones.zones.geojson`. Files are now matched by the validator's own naming rule.
- Add 8 OSM and 9 OSW scenario fixtures under `tests/unit_tests/test_files/osw_0_4`, with conversion and round-trip tests.

### 0.4.5
- Fix [BUG-4658](https://dev.azure.com/TDEI-UW/TDEI/_workitems/edit/4658) for custom polygon output by partitioning oversized OSM-derived polygons before OSW output validation. Count exterior and interior vertices using the validator's ring-closure rule, retain source tags and OSM references, and assign unique output IDs.
- Keep adjoining cuts on the configured coordinate-precision grid and leave polygons within the limit unchanged. Retain output validation and report polygons that cannot be partitioned safely.
- Add regression coverage for large relations assembled from smaller ways, a 41,842-vertex ring, holes, concave geometry, custom limits, coordinate precision, and output identity.
- Add permanent OSM fixtures and conversion tests for an oversized multipolygon, a polygon exactly at the 2,000-vertex limit, and a polygon whose outer ring and hole together exceed the limit. Verify coverage, excluded holes, preserved properties, unique IDs, and schema-valid output.

### 0.4.4
- Fix BUG-4638 by reading OSW enum values from the local dataset schemas bundled with `python-osw-validation`, replacing hardcoded lists for leaf attributes, buildings, highways, kerbs, surfaces, tactile paving, crossing markings, foot access and climb direction. Cache schema lookups without downloading schemas during conversion.
- Apply feature-specific leaf constraints: `mixed` remains valid for tree rows and woods but is preserved under `ext:*` for individual trees. Preserve other unsupported enum values under `ext:*` and retain existing OSM tag translations.
- Check copied enum fields and conversion defaults against their dataset schemas, and use the validation schema for climb values in OSW-to-OSM conversion. Report schema-loading failures instead of silently using fallback values.
- Add regression coverage for BUG-4638, schema-driven enum changes, schema-valid output, unsupported-value preservation and legacy OSM mappings. All 255 unit tests pass.

### 0.4.3
- Re-release the BUG-3726 collision-safe OSW→OSM node remapping fix so generated ways retain references to their exact `ogr2osm` node objects instead of snapping to unrelated nodes with overlapping temporary numeric IDs.
- Re-verify the regression against the San Diego dataset that produced QGIS spider-line artifacts: the 0.3.5 output contains 247 segments longer than 500 metres, while 0.4.3 produces none and preserves the source maximum segment length.

### 0.4.2
- Preserve closed custom OSM areas whose attributes do not already use the `ext:*` namespace. Unsupported ordinary tags now reach polygon normalization and are emitted as `ext:*` properties, while recognized linear features such as sidewalks, fences, and tree rows remain excluded from polygon output.
- Fix `ext:osm_id` for polygons and pedestrian zones by retaining pyosmium's original OSM way or relation ID instead of its derived area ID, which doubled IDs for areas created from ways.
- Add serializer and end-to-end regression coverage for ordinary-tagged custom polygons, linear-feature exclusion, multiple exteriors, and original OSM IDs on polygon and zone output.

### 0.4.1
- Add formatter configuration for `max_geometry_vertices`, defaulting to 2000 to match the validator. The limit is applied to OSW input and to generated OSW, so a line or polygon feature carrying more vertices is reported with the validator's own message naming the dataset, feature and counts.
- Drive `ogr2osm`'s way splitting from the same setting, raising the split point from its 1800 default. A run of coordinates too long for one OSM way becomes several ways sharing a node, so the pieces stay joined. This still applies to input the validator accepts: it counts unique vertices and ignores a ring's closing coordinate, while an OSM way counts every node reference, so a ring of exactly 2000 unique vertices is valid yet needs 2001 references.
- Add OSW and OSM fixtures at and over the limit, plus coverage for the boundary, interior rings, ring-closure exclusion, point datasets being unaffected, issue contents, `max_errors`, and the splitting behaviour.

### 0.4.0
- Validate OSW input datasets with `python-osw-validation` before OSW→OSM conversion starts, returning the validator issues on `Response.error` with `status=False` instead of converting an invalid dataset. Each reported issue names the file and feature index it came from, and repeated messages are collapsed.
- Validate the OSW dataset generated by OSM→OSW conversion before reporting success, returning the validator issues on `Response.error` with `status=False`. The check runs with the same `coordinate_precision` and `allow_zero_length_lines` used to produce the output, and can be skipped with `validate_output=False`.
- Add formatter configuration for `validate_input` (default `True`) to skip the check for datasets known to be non-compliant.
- Reject OSM input files whose node coordinates carry more decimal places than `coordinate_precision`, before any conversion work starts, for both XML and PBF inputs. This replaces the previous coordinate precision warning: conversion never adds precision, so gating the input keeps generated output within the limit.
- Return a readable error when an OSM input file cannot be parsed, instead of printing a traceback and surfacing the raw parser message. The error says the file is corrupted and gives the line and column, with parser jargon kept off the message; it reads the same whether the failure surfaces during input validation or during conversion.
- Report unreadable OSW archives in plain language -- missing file, not a zip, or no `.geojson` files inside -- instead of passing through OS error numbers and internal directory wording, and echo only the file name rather than its full path.
- Restore OSW edge endpoints from `_u_id`/`_v_id` when converting to OSM, so an edge between two different nodes that share a location keeps running between them instead of collapsing onto whichever node was created first.
- Preserve zero-length edges across both conversion directions when `allow_zero_length_lines` is set: an OSW edge whose endpoints are the same node becomes an OSM way with that node referenced twice, and such a way converts back to one node and one edge starting and ending at it. With the setting off, the edge collapses to a single point instead.
- Keep two OSW point features at the same location as two OSM nodes when `allow_zero_length_lines` is set, even with identical tags. Way vertices still merge onto the node features at their endpoints, so edges stay connected and kerb nodes stay attached.
- Apply `coordinate_precision` and `allow_zero_length_lines` to OSW input validation, matching the rules conversion runs with.
- **Breaking:** change the `allow_zero_length_lines` default to `True`, matching the validator default. Set it to `False` to drop zero-length lines or collapse them to points.
- **Breaking:** remove the warning subsystem. `Response.warnings` and `helpers/warnings.py` are gone, and conversion no longer emits non-blocking warnings.

### 0.3.7
- [BUG-4066](https://dev.azure.com/TDEI-UW/TDEI/_workitems/edit/4066/) - Clean zero-length and collapsed coordinate geometries in both OSM→OSW and OSW→OSM conversion paths.
- Preserve collapsed OSM edge/way data as valid custom OSW point features with original way tags stored under `ext:*`, avoiding invalid `nodes.geojson` properties.
- Convert collapsed OSW edges, lines, polygons, and zones to OSM node fallbacks when a coordinate is available, preserving feature tags instead of silently dropping data.
- Preserve unknown, unsupported, and invalid OSM→OSW tags under `ext:*` during normalization.
- Add zipped OSW fixtures, OSM XML fixtures, and regression coverage for zero-length edge, line, polygon, zone, and point-preservation scenarios.
- [BUG-4069](https://dev.azure.com/TDEI-UW/TDEI/_workitems/edit/4069/) - Add formatter configuration for `coordinate_precision` and `allow_zero_length_lines`, matching validator defaults and type checks.
- Add non-blocking `Response.warnings` output for coordinate precision and zero-length geometry handling in both OSM→OSW and OSW→OSM conversion paths.
- Keep coordinate precision warnings configurable without modifying generated coordinates.
- Allow zero-length LineString features only when configured; polygons and zones still require valid non-zero-area geometry.
- Add unit coverage for config validation, warning output, precision warnings, and zero-length line configuration behavior.
- [BUG-4070](https://dev.azure.com/TDEI-UW/TDEI/_workitems/edit/4070/) - Return conversion errors when no output files are generated or generated OSM XML contains no OSM entities.

### 0.3.6
- [BUG-3726](https://dev.azure.com/TDEI-UW/TDEI/_workitems/edit/3726/) - Fix OSW→OSM conversion so duplicate source/generated node IDs do not corrupt way geometry. Way and relation references now preserve the exact `ogr2osm` node/way/relation objects during sequential ID remapping, preventing QGIS spider-line artifacts from ways snapping to unrelated duplicate node IDs.
- Add regression coverage for overlapping OSW node IDs and generated IDs, asserting converted OSM ways keep short local segments instead of cross-map jumps.
- Update README badges for PyPI package version, unit test workflow status, and coverage with short cache timing.

### 0.3.5
- [BUG-3665](https://dev.azure.com/TDEI-UW/TDEI/_workitems/edit/3665) - Fix OSM→OSW export so zone boundary nodes are retained in `nodes.geojson` and zone `_w_id` references resolve to remapped sequential `_id`s, restoring OSW validation compliance for pedestrian-area geometries.
- Add regression coverage that converts a `highway=pedestrian` plaza fixture and asserts `python-osw-validation` reports zero issues.
- [ISSUE-3191](https://dev.azure.com/TDEI-UW/TDEI/_workitems/edit/3191/) - Fixed Documentation  

### 0.3.4
- Fix OSM→OSW conversion when OSM Way contains consecutive duplicate nodes (bug 3286). Instead of generating an invalid 0 length geometry, the segment is ignored.

### 0.3.3
- Fix OSM→OSW export classification so canonical OSM tags are used for semantic recognition and `ext:*` tags are preserved as extensions instead of being treated as feature-defining tags.
- Fix closed ext-only ways such as `ext:demolished:building=yes` to emit polygon output without falling through to point geometry construction.
- Fix GeoJSON node/point export so topology endpoints remain in `nodes.geojson`, keeping edge `_u_id`/`_v_id` references OSW-compliant on roundtrip validation.
- Add regression coverage for bug 3477 and serializer/compliance cases around ext-only geometries and remapped node references.

### 0.3.2
- Fix duplicate polygon `_id` generation in OSM→OSW export by assigning sequential IDs per feature type.
- Remap edge `_u_id`/`_v_id` and zone `_w_id` references to exported node IDs so references stay consistent after ID normalization.
- Harden OSM ID remapping in normalizer output with deterministic per-type counters and relation-member type-aware reference rewrites.

### 0.3.1
- Preserve custom `ext:*` features across all geometries: ext-only points keep numeric IDs (no `p` prefix), ext-only lines/polygons are retained, and custom attributes are emitted in the appropriate GeoJSON file.
- Add schema-safe handling for ext-only geometries during construction to avoid missing-ref crashes.
- Emit GeoJSON with indentation for easier inspection.

### 0.3.0
- Update converters to emit OSW 0.3 schema id and support new vegetation features (trees, tree rows, woods).
- Extend OSW normalizers to keep `leaf_cycle` and `leaf_type` where allowed for points, lines, and polygons.
- Add unit coverage for OSW 0.3 natural feature handling.
- Expand OSM normalizer coverage and robustness: preserve non-compliant/unknown tags as `ext:*`, canonicalize JSON ext values, normalize elevation from 3D geometries, tolerate string IDs, and harden edge-case handling with tests.
- OSW→OSM improvements: promote invalid/unknown fields (incl. dict/list) to `ext:*`, set `version="1"` for visible elements, derive `ext:elevation` from Z coords, and keep invalid incline/climb values under `ext:` instead of dropping them.
- OSM→OSW improvements: verify OSW 0.3 `$schema` headers, export tree/tree_row/wood features, treat `ext:` tags as valid identifiers in OSW normalizers for filtering, and add multi-exterior handling tests for zones/polygons plus line parsing guards.
- Added extensive unit tests for osm/osw normalizers and graph serializers (filters, geojson import/export, zebra crossing mapping, kerb/foot validators, invalid line/polygon/zone branches, ref normalization, etc.).
- Added fixtures for vegetation and 3D elevation scenarios (`tree-test.xml`) and custom-property round-trip checks.
- Implemented collision-free ID handling: sequential remapping of nodes/ways/relations on OSW→OSM export with reference rewrites, plus tests confirming sequential IDs and schema/tag updates.

### 0.2.13
- Added default `version="1"` attribute to all nodes, ways, and relations generated during OSW→OSM conversion.
- Introduced unit test coverage to verify version attributes are written for all OSM elements.

### 0.2.12
- Updated OSMTaggedNodeParser to apply the OSW node and point filters with normalization before adding loose tagged nodes, ensuring non-compliant features like crossings are no longer emitted.
- Extended serializer tests to cover the new tagged-node behavior, confirming that compliant kerb features are retained while schema-invalid crossings are skipped.
- Updated GeoJSON node export to normalize IDs, retain full OSM identifiers, and skip non-OSW features so schema-invalid crossings are no longer emitted.
- Ensured only synthetic node IDs have their prefix trimmed, fixing the prior bug where numeric IDs lost the leading digit and caused _id/ext:osm_id mismatches.
- Expanded serializer tests to cover OSW-compliant node export, rejection of non-compliant crossings, and prefix handling for generated point IDs. 
- Refined GeoJSON export to filter nodes using tag-only metadata, preventing schema-invalid features from being emitted.
- Normalized ext:osm_id handling to preserve full numeric identifiers while trimming prefixed synthetic values.


### 0.2.11
- Retain numeric `incline` values and new `length` tags during way normalization
- Recognize any `highway=steps` way as stairs, preserving valid `climb` tags
- Add compliance test verifying `incline` survives OSW→OSM→OSW roundtrips

### 0.2.10
- Removed `climb` tag generation from OSM normalizer

### 0.2.9
- Retain existing `incline` and `climb` tags when converting OSW to OSM
- Add `climb` tag when missing and `incline` is provided
- Expanded unit tests for incline/climb handling

### 0.2.8
- Fixed [BUG 2040](https://dev.azure.com/TDEI-UW/TDEI/_workitems/edit/2040)
- Removing the width tag if the width is not float or integer
- Added unit test cases

### 0.2.7
- Fixed [BUG 1654](https://dev.azure.com/TDEI-UW/TDEI/_workitems/edit/1654)
- Added functionality to retain the `ext` tags
## Unit Tests
- Verified all output files are valid GeoJSON FeatureCollections
- Ensured `nodes` files contain only Point geometries
- Validated that all feature `_id` properties are strings
- Asserted no features are missing geometry or coordinates
- Checked that no duplicate `_id` values exist within any generated file

### 0.2.6
- Added unit test cases
- Added unit test cases pipeline
- Added support to upload test cases results on Azure blob

### 0.2.5
- Fixes XML Parsing issue

### 0.2.4
- Fixes MemoryError issue

### 0.2.3
- Fixes dependencies

### 0.2.2
- Fixes the issues with multiple files generated during the conversion.

### 0.2.1
- Adds support for OSM.XML in addition to OSM.PBF file format


### 0.2.0
- Added internal extensions (lines, zones and polygons)
- Made all OSW files optional
- Filter areas out of edges
- Remove osm_id tag from nodes and points
- Add one character prefix to extension id's to avoid collisions
- Create a zone/polygon entity for each exterior and include interiors of each polygon
- Fix bug in circular ways where edges did not meet end-to-end
- Remove internal nodes which serve no purpose
- Add _id to edges
- Update OSM Normalizer: No need to manipulate tactile_paving, remove OSW generated fields
- Update OSW Normalizer: bring normalizer a step close to being based of schema file, update normalizer to OSW 0.2


### 0.0.3
- Added init files
- Added prefix


### 0.0.2
- Introduces OSW to OSM convertor which converts OSW(geojson) files to OSM(xml) format.
- Added example.py file which demonstrate how to use the package
- Updated README.md file
- Updated CHANGELOG.md file
- Added dependencies to requirements.txt


### 0.0.1
- Introduces OSM to OSW convertor which converts OSM(pbf) file to OSW format.
- Added example.py file which demonstrate how to use the package
- Added unit test cases
- Added README.md file
- Added CHANGELOG.md file
- Added test.pypi pipeline
