import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from src.osm_osw_reformatter import Formatter
from src.osm_osw_reformatter.serializer.osm.osm_normalizer import OSMNormalizer
from src.osm_osw_reformatter.serializer.osw.osw_normalizer import (
    OSW_SCHEMA_ID,
    OSWPointNormalizer,
    OSWPolygonNormalizer,
    OSWWayNormalizer,
    OSWZoneNormalizer,
    _dataset_property_schema,
    roadside_fields,
)

_DATASETS = ('nodes', 'edges', 'points', 'lines', 'polygons', 'zones')
FIXTURE = Path(__file__).parents[1] / 'test_files' / 'osw_0_4_features.osm'
SHELTER = {'amenity': 'shelter', 'shelter_type': 'public_transport'}
ROADS = [
    {'highway': highway} for highway in (
        'primary', 'secondary', 'tertiary', 'residential', 'service', 'trunk',
        'unclassified', 'track', 'living_street', 'pedestrian', 'primary_link',
    )
] + [{'highway': 'service', 'service': service} for service in ('driveway', 'alley', 'parking_aisle')]
NON_ROADS = [
    {'highway': 'footway'},
    {'highway': 'footway', 'footway': 'sidewalk'},
    {'highway': 'footway', 'footway': 'crossing'},
    {'highway': 'footway', 'footway': 'traffic_island'},
    {'highway': 'steps'},
    {'highway': 'cycleway'},
]


class TestWays(unittest.TestCase):
    def test_every_roadside_field_is_kept_on_every_road(self):
        self.assertEqual(len(roadside_fields()), 54)
        # "unknown" is valid for every roadside field, numeric ones included.
        roadside = {field: 'unknown' for field in roadside_fields()}
        for road in ROADS:
            with self.subTest(road=road):
                result = OSWWayNormalizer({**road, **roadside}).normalize()
                self.assertEqual({key: result.get(key) for key in roadside}, roadside)

    def test_roadside_fields_are_extensions_on_other_edges(self):
        for tags in NON_ROADS:
            with self.subTest(tags=tags):
                result = OSWWayNormalizer({**tags, 'bike_lane:left': 'yes'}).normalize()
                self.assertNotIn('bike_lane:left', result)
                self.assertEqual(result['ext:bike_lane:left'], 'yes')

    def test_roadside_numbers_and_limits(self):
        cases = (
            ('roadside:left:total_width', '0', 0.0),
            ('bike_lane:left:width', '500', 500.0),
            ('bike_lane:left:width', '900', None),
            ('bike_lane:left:width', '-1', None),
            ('bike_lane:left:width', 'NaN', None),
            ('bike_lane:left:width', 'inf', None),
            ('bike_lane:left:width', '2 m', None),
            ('sideslope:right:incline', '-1', -1.0),
            ('sideslope:right:cross_slope', '1.01', None),
        )
        for field, value, expected in cases:
            with self.subTest(field=field, value=value):
                result = OSWWayNormalizer({'highway': 'primary', field: value}).normalize()
                if expected is None:
                    self.assertNotIn(field, result)
                    self.assertEqual(result['ext:' + field], value)
                else:
                    self.assertEqual(result[field], expected)
                    self.assertNotIn('ext:' + field, result)

    def test_unsupported_roadside_values_become_extensions(self):
        for field, value in (
            ('paved_shoulder:left:separation', 'foo'),
            ('sidewalk:left', 'yes'),
            ('bike_lane', 'yes'),
        ):
            with self.subTest(field=field):
                result = OSWWayNormalizer({'highway': 'primary', field: value}).normalize()
                self.assertNotIn(field, result)
                self.assertEqual(result['ext:' + field], value)

    def test_cycleway_and_track(self):
        for highway in ('cycleway', 'track'):
            for surface in ('chipseal', 'sand'):
                with self.subTest(highway=highway, surface=surface):
                    normalizer = OSWWayNormalizer({'highway': highway, 'surface': surface})
                    self.assertTrue(normalizer.filter())
                    self.assertEqual(normalizer.normalize(), {'highway': highway, 'surface': surface})
        self.assertFalse(OSWWayNormalizer({'highway': 'cycleway'}).is_road())
        self.assertTrue(OSWWayNormalizer({'highway': 'track'}).is_road())

    def test_foot_is_kept_and_defaults_to_yes(self):
        for highway in ('pedestrian', 'living_street', 'footway', 'steps'):
            for value, expected in (('no', 'no'), ('designated', 'designated'), (None, 'yes'), ('bad', 'yes')):
                with self.subTest(highway=highway, value=value):
                    tags = {'highway': highway, **({'foot': value} if value else {})}
                    self.assertEqual(OSWWayNormalizer(tags).normalize()['foot'], expected)

    def test_zone_foot_is_kept(self):
        for value, expected in (('no', 'no'), (None, 'yes'), ('bad', 'yes')):
            tags = {'highway': 'pedestrian', **({'foot': value} if value else {})}
            result = OSWZoneNormalizer(tags).normalize()
            self.assertEqual(result['foot'], expected)
            self.assertEqual(result.get('ext:foot'), 'bad' if value == 'bad' else None)

    def test_out_of_range_numbers_become_extensions(self):
        for highway, field, value in (
            ('primary', 'width', '900'), ('footway', 'width', '-1'), ('primary', 'incline', '10'),
            ('primary', 'incline', 'nan'), ('steps', 'step_count', '900'),
        ):
            with self.subTest(field=field, value=value):
                result = OSWWayNormalizer({'highway': highway, field: value}).normalize()
                self.assertNotIn(field, result)
                self.assertEqual(result['ext:' + field], value)

    def test_cross_slope(self):
        result = OSWWayNormalizer({'highway': 'footway', 'incline:across': '0.02'}).normalize()
        self.assertEqual(result['cross_slope'], 0.02)
        self.assertNotIn('ext:incline:across', result)
        result = OSWWayNormalizer({'highway': 'footway', 'incline:across': '2'}).normalize()
        self.assertNotIn('cross_slope', result)
        self.assertEqual(result['ext:incline:across'], '2')

    def test_slope_units(self):
        for source, field in (
            ('incline', 'incline'), ('incline:across', 'cross_slope'),
            ('bike_lane:left:incline', 'bike_lane:left:incline'),
            ('sideslope:left:cross_slope', 'sideslope:left:cross_slope'),
        ):
            for value, expected in (('5%', 0.05), ('-8.3 %', -0.083), ('45°', 1.0), ('0.05', 0.05)):
                with self.subTest(source=source, value=value):
                    result = OSWWayNormalizer({'highway': 'primary', source: value}).normalize()
                    self.assertEqual(result[field], expected)
            for value in ('150%', 'up', '%'):
                with self.subTest(source=source, value=value):
                    result = OSWWayNormalizer({'highway': 'primary', source: value}).normalize()
                    self.assertNotIn(field, result)
                    self.assertEqual(result['ext:' + source], value)


class TestPointsAndPolygons(unittest.TestCase):
    def test_new_points(self):
        for tags in (
            {'amenity': 'bicycle_parking'}, {'man_made': 'street_cabinet'}, {'public_transport': 'platform'},
        ):
            with self.subTest(tags=tags):
                self.assertTrue(OSWPointNormalizer(tags).filter())
                self.assertEqual(OSWPointNormalizer(tags).normalize(), tags)

    def test_shelter(self):
        for normalizer in (OSWPointNormalizer, OSWPolygonNormalizer):
            for tags in (SHELTER, {'public_transport': 'shelter'}, {**SHELTER, 'public_transport': 'shelter'}):
                with self.subTest(normalizer=normalizer.__name__, tags=tags):
                    self.assertTrue(normalizer(tags).filter())
                    self.assertEqual(normalizer(tags).normalize(), {'public_transport': 'shelter'})

    def test_shelter_keeps_other_tags(self):
        self.assertEqual(
            OSWPointNormalizer({**SHELTER, 'public_transport': 'platform'}).normalize(),
            {'public_transport': 'shelter', 'ext:public_transport': 'platform'},
        )

    def test_other_shelters_are_not_public_transport(self):
        tags = {'amenity': 'shelter', 'shelter_type': 'picnic_shelter'}
        self.assertFalse(OSWPointNormalizer(tags).filter())
        self.assertEqual(
            OSWPolygonNormalizer(tags).normalize(),
            {'ext:amenity': 'shelter', 'ext:shelter_type': 'picnic_shelter'},
        )

    def test_building_shelter_stays_a_building(self):
        result = OSWPolygonNormalizer({'building': 'yes', **SHELTER}).normalize()
        self.assertEqual(result['building'], 'yes')
        self.assertNotIn('public_transport', result)


class TestToOSM(unittest.TestCase):
    def test_osm_tag_mappings(self):
        tags = OSMNormalizer().filter_tags({
            'highway': 'primary', 'cross_slope': '0.02', 'bike_lane:left:width': 'unknown',
        })
        self.assertEqual(tags, {
            'highway': 'primary', 'incline:across': '0.02', 'bike_lane:left:width': 'unknown',
        })
        self.assertEqual(OSMNormalizer().filter_tags({'public_transport': 'shelter'}), SHELTER)
        self.assertEqual(
            OSMNormalizer().filter_tags({'public_transport': 'platform'}), {'public_transport': 'platform'},
        )
        self.assertEqual(OSMNormalizer().filter_tags({'cross_slope': 'steep'}), {'ext:cross_slope': 'steep'})

    def test_empty_fields_do_not_replace_extensions(self):
        for field in ('incline', 'cross_slope', 'width', 'climb', 'step_count'):
            with self.subTest(field=field):
                tags = {'highway': 'steps', field: '', f'ext:{field}': 'up'}
                self.assertEqual(OSMNormalizer().filter_tags(tags)[f'ext:{field}'], 'up')


class TestConversion(unittest.IsolatedAsyncioTestCase):
    async def convert(self, path):
        with tempfile.TemporaryDirectory() as workdir:
            result = await Formatter(
                workdir=workdir, file_path=str(path), prefix='osw04',
            ).osm2osw()
            # Output is validated against the declared schema by default.
            self.assertTrue(result.status, result.error)
            return {
                Path(file).name.split('.')[-2]: json.loads(Path(file).read_text())
                for file in result.generated_files
            }

    async def test_fixture_converts_to_valid_osw_0_4(self):
        datasets = await self.convert(FIXTURE)
        self.assertEqual(set(datasets), {'nodes', 'edges', 'points', 'polygons'})
        for name, data in datasets.items():
            with self.subTest(dataset=name):
                self.assertEqual(data['$schema'], OSW_SCHEMA_ID)
                self.assertIn('/0.4/', data['$schema'])

        def identifiers(name):
            keys = ('amenity', 'man_made', 'public_transport')
            return sorted(
                (key, feature['properties'][key])
                for feature in datasets[name]['features'] for key in keys if key in feature['properties']
            )

        self.assertEqual(identifiers('points'), [
            ('amenity', 'bicycle_parking'), ('man_made', 'street_cabinet'),
            ('public_transport', 'platform'), ('public_transport', 'shelter'),
        ])
        self.assertEqual(identifiers('polygons'), [('public_transport', 'shelter')])

        edges = [feature['properties'] for feature in datasets['edges']['features']]
        self.assertEqual(len(edges), 16)
        self.assertEqual(sum(edge.get('bike_lane:right:width') == 'unknown' for edge in edges), 13)
        invalid = next(edge for edge in edges if edge.get('name') == 'Invalid roadside')
        self.assertNotIn('bike_lane:left:width', invalid)
        self.assertEqual(invalid['ext:bike_lane:left:width'], '900')

    async def test_every_schema_field_and_value_round_trips(self):
        """Convert every 0.4 feature type, field and value to OSM and back."""
        header = {'$schema': OSW_SCHEMA_ID, 'type': 'FeatureCollection'}
        expected, features = {}, {name: [] for name in _DATASETS}

        def values(definition):
            if 'enum' in definition:
                return definition['enum']
            if 'anyOf' in definition:
                return ['unknown', definition['minimum'], definition['maximum']]
            if definition['type'] in ('number', 'integer'):
                return [definition['minimum'], definition['maximum']]
            return ['Some text']

        def add(dataset, tags):
            index = len(expected)
            key = f't{index}'
            expected[key] = (dataset, tags)
            x, y = round(-122 + index % 1000 * 0.001, 7), round(40 + index // 1000 * 0.001, 7)
            corners = [[x, y], [round(x + 0.0003, 7), y], [x, round(y + 0.0003, 7)], [x, y]]
            geometry = {
                'points': {'type': 'Point', 'coordinates': [x, y]},
                'nodes': {'type': 'Point', 'coordinates': [x, y]},
                'polygons': {'type': 'Polygon', 'coordinates': [corners]},
                'zones': {'type': 'Polygon', 'coordinates': [corners]},
            }.get(dataset, {'type': 'LineString', 'coordinates': corners[:2]})
            properties = {**tags, '_id': key, 'ext:key': key}
            if dataset in ('edges', 'zones'):
                ids = [f'n{index}_{corner}' for corner in range(3 if dataset == 'zones' else 2)]
                if dataset == 'edges':
                    properties.update(_u_id=ids[0], _v_id=ids[1])
                else:
                    properties['_w_id'] = [*ids, ids[0]]
                for node_id, point in zip(ids, corners):
                    features['nodes'].append({
                        'type': 'Feature', 'properties': {'_id': node_id},
                        'geometry': {'type': 'Point', 'coordinates': point},
                    })
            features[dataset].append({'type': 'Feature', 'properties': properties, 'geometry': geometry})

        for dataset in _DATASETS:
            for branch in _dataset_property_schema(dataset)['anyOf']:
                base = {
                    key: branch['properties'][key]['enum'][0]
                    for key in branch['required'] if not key.startswith('_')
                }
                add(dataset, base)
                for field, definition in branch['properties'].items():
                    if not field.startswith('_') and field != 'length':
                        for value in values(definition):
                            add(dataset, {**base, field: value})

        with tempfile.TemporaryDirectory() as workdir:
            archive_path = Path(workdir, 'all.zip')
            with zipfile.ZipFile(archive_path, 'w') as archive:
                for name, items in features.items():
                    archive.writestr(f'all.{name}.geojson', json.dumps({**header, 'features': items}))
            osm = Formatter(workdir=workdir, file_path=str(archive_path), prefix='all').osw2osm()
            self.assertTrue(osm.status, osm.error)
            datasets = await self.convert(osm.generated_files)

        actual = {}
        for name, data in datasets.items():
            for feature in data['features']:
                tags = {
                    key: value for key, value in feature['properties'].items()
                    if not key.startswith('_') and key not in ('ext:osm_id', 'length')
                }
                if name == 'zones':
                    tags.pop('ext:area', None)
                if 'ext:key' in tags:
                    actual[tags.pop('ext:key')] = (name, tags)
        implied_foot = ('footway', 'steps', 'pedestrian', 'living_street')
        for dataset, tags in expected.values():
            if tags.get('highway') in implied_foot:
                tags.setdefault('foot', 'yes')
        self.assertGreater(len(expected), 4000)
        self.assertEqual(actual, expected)

    async def convert_way(self, refs, tags):
        with tempfile.TemporaryDirectory() as workdir:
            path = Path(workdir, 'way.osm')
            path.write_text(
                '<osm version="0.6">'
                '<node id="1" version="1" lat="47.6" lon="-122.3"/>'
                '<node id="2" version="1" lat="47.6" lon="-122.299"/>'
                '<node id="3" version="1" lat="47.601" lon="-122.299"/>'
                '<way id="9" version="1">' + ''.join(f'<nd ref="{ref}"/>' for ref in refs)
                + ''.join(f'<tag k="{key}" v="{value}"/>' for key, value in tags.items()) + '</way></osm>'
            )
            return await self.convert(path)

    async def test_cycleway_and_track_areas_stay_custom_polygons(self):
        for highway in ('cycleway', 'track'):
            with self.subTest(highway=highway):
                datasets = await self.convert_way([1, 2, 3, 1], {'highway': highway, 'area': 'yes'})
                self.assertEqual(datasets['polygons']['features'][0]['properties']['ext:highway'], highway)

    async def test_isolated_loop_is_kept_as_one_closed_edge(self):
        datasets = await self.convert_way([1, 2, 3, 1], {'highway': 'track'})
        self.assertEqual(set(datasets), {'nodes', 'edges'})
        self.assertEqual(len(datasets['nodes']['features']), 1)
        edge, = datasets['edges']['features']
        self.assertEqual(edge['geometry']['coordinates'], [
            [-122.3, 47.6], [-122.299, 47.6], [-122.299, 47.601], [-122.3, 47.6],
        ])
        self.assertEqual(edge['properties']['_u_id'], edge['properties']['_v_id'])

    async def test_platform_way_is_a_custom_line_unless_it_is_a_path(self):
        datasets = await self.convert_way([1, 2, 3], {'public_transport': 'platform', 'name': 'A'})
        self.assertEqual(set(datasets), {'lines'})
        properties = datasets['lines']['features'][0]['properties']
        self.assertEqual(properties['ext:public_transport'], 'platform')
        self.assertEqual(properties['ext:name'], 'A')

        datasets = await self.convert_way([1, 2, 3], {'public_transport': 'platform', 'highway': 'footway'})
        self.assertEqual(set(datasets), {'nodes', 'edges'})

    async def test_unmarked_way_with_foot_is_a_custom_line(self):
        datasets = await self.convert_way([1, 2], {'foot': 'no', 'ext:kind': 'detour'})
        properties = datasets['lines']['features'][0]['properties']
        self.assertEqual((properties['ext:foot'], properties['ext:kind']), ('no', 'detour'))

    async def test_oversized_shelter_is_partitioned(self):
        source = Path(__file__).parents[1] / 'test_files' / 'bug_4658' / 'multipolygon_over_limit.osm'
        text = source.read_text()
        tag = '<tag k="natural" v="wood" />'
        self.assertEqual(text.count(tag), 1)
        text = text.replace(
            tag, '<tag k="amenity" v="shelter" /><tag k="shelter_type" v="public_transport" />',
        )
        with tempfile.TemporaryDirectory() as workdir:
            path = Path(workdir, 'shelter.osm')
            path.write_text(text)
            polygons = (await self.convert(path))['polygons']['features']
        self.assertGreater(len(polygons), 1)
        for polygon in polygons:
            self.assertEqual(polygon['properties']['public_transport'], 'shelter')


if __name__ == '__main__':
    unittest.main()
