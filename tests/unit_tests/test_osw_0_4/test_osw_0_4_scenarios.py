"""Convert the small OSW 0.4 scenario files in test_files/osw_0_4.

Each fixture covers one scenario and is checked against hand-written results.
Both directions validate their input and output by default.
"""
import json
import tempfile
import unittest
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from src.osm_osw_reformatter import Formatter
from src.osm_osw_reformatter.serializer.osw.osw_normalizer import OSW_SCHEMA_ID

FIXTURES = Path(__file__).parents[1] / 'test_files' / 'osw_0_4'
OSM_FILES = sorted((FIXTURES / 'osm').glob('*.osm'))
OSW_FILES = sorted(
    path for path in (FIXTURES / 'osw').glob('*.zip') if path.stem != 'invalid_roadside_fields'
)

KERB = {'barrier': 'kerb'}
FOOTWAY = {'highway': 'footway'}
SIDEWALK = {**FOOTWAY, 'footway': 'sidewalk'}
CROSSING = {**FOOTWAY, 'footway': 'crossing'}
ISLAND = {**FOOTWAY, 'footway': 'traffic_island'}
YES = {'foot': 'yes'}


def dataset_name(path):
    return Path(path).name.split('.')[-2]


def tags_of(dataset, feature):
    """The feature's own tags, without generated ids and lengths."""
    ignored = {'ext:osm_id', 'length'} | ({'ext:area'} if dataset == 'zones' else set())
    return {
        key: value for key, value in feature['properties'].items()
        if not key.startswith('_') and key not in ignored
    }


def tagged(datasets):
    """(dataset, tags) of every feature except bare nodes, in a stable order."""
    found = [
        (name, tags_of(name, feature)) for name, features in datasets.items() for feature in features
    ]
    return sorted(
        ((name, tags) for name, tags in found if tags),
        key=lambda item: (item[0], json.dumps(item[1], sort_keys=True)),
    )


def read_zip(path):
    with zipfile.ZipFile(path) as archive:
        return {
            dataset_name(name): json.loads(archive.read(name))['features'] for name in archive.namelist()
        }


class ScenarioTestCase(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workdir = directory.name

    async def to_osw(self, path, prefix='osw'):
        """Return the output datasets, and a zip of them that can be converted again."""
        result = await Formatter(workdir=self.workdir, file_path=str(path), prefix=prefix).osm2osw()
        self.assertTrue(result.status, result.error)
        datasets = {}
        archive_path = Path(self.workdir, f'{prefix}.zip')
        with zipfile.ZipFile(archive_path, 'w') as archive:
            for file in result.generated_files:
                content = json.loads(Path(file).read_text())
                self.assertEqual(content['$schema'], OSW_SCHEMA_ID)
                datasets[dataset_name(file)] = content['features']
                archive.write(file, Path(file).name)
        return datasets, archive_path

    def to_osm(self, path, prefix='osm'):
        result = Formatter(workdir=self.workdir, file_path=str(path), prefix=prefix).osw2osm()
        self.assertTrue(result.status, result.error)
        return result.generated_files


class TestOSMScenarios(ScenarioTestCase):
    def test_there_are_enough_fixtures(self):
        self.assertGreaterEqual(len(OSM_FILES), 8)
        self.assertGreaterEqual(len(OSW_FILES), 8)

    async def check(self, name, expected):
        """Compare tagged features, as (dataset, OSM id): tags. Returns the datasets."""
        datasets, _ = await self.to_osw(FIXTURES / 'osm' / f'{name}.osm')
        actual = {}
        for dataset, features in datasets.items():
            for feature in features:
                tags = tags_of(dataset, feature)
                if tags:
                    key = (dataset, int(feature['properties']['ext:osm_id']))
                    # The pieces of a split way all carry the same tags.
                    self.assertEqual(actual.setdefault(key, tags), tags)
        self.assertEqual(actual, expected)
        return datasets

    def edge_ends(self, datasets):
        """How many edge ends meet at each OSM node."""
        osm_ids = {
            node['properties']['_id']: int(node['properties']['ext:osm_id']) for node in datasets['nodes']
        }
        return Counter(
            osm_ids[edge['properties'][end]] for edge in datasets['edges'] for end in ('_u_id', '_v_id')
        )

    async def test_pedestrian_network(self):
        datasets = await self.check('pedestrian_network', {
            ('nodes', 2): {**KERB, 'kerb': 'lowered', 'tactile_paving': 'yes'},
            ('nodes', 5): {**KERB, 'kerb': 'raised', 'tactile_paving': 'no'},
            ('edges', 101): {**SIDEWALK, **YES, 'surface': 'concrete', 'width': 1.8, 'name': '1st Ave'},
            ('edges', 102): {**CROSSING, **YES, 'crossing:markings': 'zebra'},
            ('edges', 103): {**ISLAND, **YES},
            ('edges', 104): {**CROSSING, **YES, 'crossing:markings': 'no'},
            ('edges', 105): {**SIDEWALK, **YES},
            ('edges', 106): {'highway': 'steps', **YES, 'step_count': 12, 'climb': 'up'},
        })
        # The six ways form one connected chain.
        self.assertEqual(self.edge_ends(datasets), {1: 1, 2: 2, 3: 2, 4: 2, 5: 2, 6: 2, 7: 1})

    async def test_roadside_fields(self):
        await self.check('roadside_fields', {
            ('edges', 201): {
                'highway': 'primary', 'sidewalk:left': 'separate', 'sidewalk:right': 'no',
                'roadside:right': 'yes', 'roadside:right:total_width': 4.5,
                'bike_lane:left': 'yes', 'bike_lane:left:width': 1.5,
                'bike_lane:left:surface': 'asphalt', 'bike_lane:left:separation': 'painted_line',
            },
            ('edges', 202): {
                'highway': 'residential',
                'unpaved_shoulder:left': 'yes', 'unpaved_shoulder:left:width': 'unknown',
                'sideslope:left': 'yes', 'ext:sideslope:left:incline': '-5%', 'sideslope:left:cross_slope': 0.1,
            },
            ('edges', 203): {'highway': 'service', 'service': 'alley', 'paved_shoulder:right': 'no'},
            # 0.4 has no unsided fields, and allows roadside fields on roads only.
            ('edges', 204): {'highway': 'secondary', 'ext:bike_lane': 'yes', 'ext:bike_lane:width': '2'},
            ('edges', 205): {**FOOTWAY, **YES, 'ext:bike_lane:left': 'yes'},
        })

    async def test_cycleway_junction(self):
        datasets = await self.check('cycleway_junction', {
            ('edges', 301): {'highway': 'residential', 'name': 'Pine St', 'bike_lane:right': 'no'},
            ('edges', 302): {'highway': 'cycleway', 'surface': 'asphalt', 'width': 3.0, 'foot': 'designated'},
            ('edges', 303): {'highway': 'track', 'surface': 'gravel', 'sideslope:right': 'yes'},
        })
        # Both the road and the cycleway are split where they cross.
        self.assertEqual(self.edge_ends(datasets), {1: 1, 2: 4, 3: 2, 4: 1, 5: 1, 6: 1})

    async def test_street_furniture(self):
        # Node 413 is amenity=shelter, which is not an OSW point type, so it is left out.
        await self.check('street_furniture', {
            ('points', 401): {'amenity': 'bicycle_parking', 'ext:capacity': '8'},
            ('points', 402): {'man_made': 'street_cabinet'},
            ('points', 403): {'public_transport': 'platform', 'ext:highway': 'bus_stop'},
            ('points', 404): {'public_transport': 'shelter'},
            ('points', 405): {'amenity': 'bench'},
            ('points', 406): {'amenity': 'waste_basket'},
            ('points', 407): {'power': 'pole'},
            ('points', 408): {'emergency': 'fire_hydrant'},
            ('points', 409): {'man_made': 'manhole'},
            ('points', 410): {'barrier': 'bollard'},
            ('points', 411): {'highway': 'street_lamp'},
            ('points', 412): {'natural': 'tree', 'leaf_type': 'broadleaved', 'leaf_cycle': 'deciduous'},
        })

    async def test_lines_and_platforms(self):
        await self.check('lines_and_platforms', {
            ('lines', 501): {'barrier': 'fence', 'ext:height': '2'},
            ('lines', 502): {'natural': 'tree_row', 'leaf_type': 'needleleaved', 'leaf_cycle': 'evergreen'},
            ('lines', 503): {'ext:public_transport': 'platform', 'ext:name': 'Bay 2'},
            ('edges', 504): {**FOOTWAY, **YES, 'name': 'Bay 3', 'ext:public_transport': 'platform'},
        })

    async def test_areas(self):
        datasets = await self.check('areas', {
            ('polygons', 601): {
                'building': 'retail', 'name': 'Corner Shop', 'opening_hours': 'Mo-Fr 09:00-17:00',
            },
            ('polygons', 650): {'building': 'apartments'},
            ('polygons', 604): {'natural': 'wood', 'leaf_type': 'mixed', 'name': 'Grove'},
            ('polygons', 605): {'public_transport': 'shelter'},
            ('polygons', 606): {'ext:amenity': 'shelter', 'ext:shelter_type': 'public_transport'},
            ('zones', 607): {'highway': 'pedestrian', **YES, 'surface': 'paving_stones', 'name': 'Plaza'},
            ('zones', 608): {'highway': 'pedestrian', 'foot': 'no'},
        })
        rings = {
            feature['properties'].get('building'): len(feature['geometry']['coordinates'])
            for feature in datasets['polygons']
        }
        self.assertEqual(rings['apartments'], 2)

    async def test_slopes_and_foot(self):
        await self.check('slopes_and_foot', {
            ('edges', 701): {**FOOTWAY, **YES, 'incline': 0.05, 'cross_slope': 0.02},
            ('edges', 702): {**SIDEWALK, **YES, 'ext:incline': '-8.3%', 'ext:cross_slope': '-2 %'},
            ('edges', 703): {'highway': 'pedestrian', 'foot': 'no'},
            ('edges', 704): {'highway': 'tertiary', 'foot': 'designated', 'ext:incline:across': '0.01'},
            ('edges', 705): {'highway': 'steps', 'foot': 'no', 'ext:incline': 'up'},
        })

    async def test_invalid_values(self):
        await self.check('invalid_values', {
            ('nodes', 11): {**KERB, 'kerb': 'lowered', 'ext:tactile_paving': 'maybe'},
            ('edges', 801): {
                'highway': 'primary', 'ext:width': '900', 'ext:incline': '10',
                'ext:bike_lane:left:width': '2 m', 'ext:bike_lane:right:separation': 'hedge',
                'ext:sidewalk:left': 'yes',
            },
            ('edges', 802): {**FOOTWAY, **YES, 'ext:width': '-1', 'ext:surface': 'lava', 'ext:foot': 'sometimes'},
            ('edges', 803): {'highway': 'steps', **YES, 'ext:step_count': '900', 'ext:climb': 'sideways'},
            ('edges', 804): {**CROSSING, **YES, 'ext:crossing:markings': 'glitter'},
            ('edges', 805): {'highway': 'track', 'ext:sideslope:left:incline': 'up'},
        })

    async def test_every_file_is_stable_after_a_round_trip(self):
        for path in OSM_FILES:
            with self.subTest(file=path.name):
                first, archive = await self.to_osw(path, f'{path.stem}_1')
                again, _ = await self.to_osw(self.to_osm(archive, path.stem), f'{path.stem}_2')
                self.assertEqual(tagged(again), tagged(first))
                self.assertEqual(
                    {name: len(features) for name, features in again.items()},
                    {name: len(features) for name, features in first.items()},
                )


class TestOSWScenarios(ScenarioTestCase):
    def check(self, name, expected):
        """Compare the tags of every tagged OSM element. Returns the XML root."""
        root = ElementTree.parse(self.to_osm(FIXTURES / 'osw' / f'{name}.zip')).getroot()
        actual = []
        for element in root:
            tags = {tag.get('k'): tag.get('v') for tag in element.findall('tag')}
            tags.pop('_id', None)
            if tags:
                actual.append((element.tag, tags))
        self.assertCountEqual(actual, expected)
        return root

    def test_pedestrian_network(self):
        root = self.check('pedestrian_network', [
            ('node', {**KERB, 'kerb': 'flush', 'tactile_paving': 'yes'}),
            ('node', {**KERB, 'kerb': 'rolled'}),
            # foot=yes is implied on footways, so it is not written.
            ('way', {
                **SIDEWALK, 'surface': 'concrete', 'width': '1.8', 'incline': '0.03', 'cross_slope': '0.02',
            }),
            ('way', {**CROSSING, 'crossing:markings': 'ladder'}),
            ('way', {**ISLAND, 'foot': 'designated'}),
            ('way', {'highway': 'steps', 'foot': 'no', 'step_count': '8', 'climb': 'down'}),
        ])
        self.assertEqual(len(root.findall('node')), 5)
        uses = Counter(nd.get('ref') for nd in root.iter('nd'))
        self.assertEqual(sorted(uses.values()), [1, 1, 2, 2, 2])

    def test_roadside_fields(self):
        self.check('roadside_fields', [
            ('way', {
                'highway': 'primary', 'sidewalk:left': 'separate', 'sidewalk:right': 'unknown',
                'roadside:left': 'yes', 'roadside:left:total_width': '6.5',
                'bike_lane:left': 'yes', 'bike_lane:left:width': '1.5',
                'bike_lane:left:separation': 'painted_line',
            }),
            ('way', {
                'highway': 'residential', 'paved_shoulder:right': 'yes',
                'paved_shoulder:right:surface': 'chipseal', 'paved_shoulder:right:incline': '0.04',
                'paved_shoulder:right:cross_slope': '-0.02',
            }),
            ('way', {
                'highway': 'service', 'service': 'driveway', 'unpaved_shoulder:left': 'no',
                'sideslope:right': 'unknown', 'sideslope:right:width': 'unknown',
            }),
            ('way', {'highway': 'living_street', 'bike_lane:right': 'no'}),
        ])

    def test_cycleways_and_tracks(self):
        self.check('cycleways_and_tracks', [
            ('way', {'highway': 'cycleway', 'surface': 'asphalt', 'width': '3.0', 'foot': 'designated'}),
            ('way', {'highway': 'cycleway', 'cross_slope': '-0.01'}),
            ('way', {'highway': 'track', 'surface': 'gravel', 'incline': '-0.12', 'sideslope:left': 'yes'}),
        ])

    def test_street_furniture(self):
        self.check('street_furniture', [
            ('node', {'amenity': 'bicycle_parking'}),
            ('node', {'man_made': 'street_cabinet'}),
            ('node', {'public_transport': 'platform'}),
            ('node', {'public_transport': 'shelter'}),
            ('node', {'amenity': 'bench'}),
            ('node', {'natural': 'tree', 'leaf_type': 'needleleaved', 'leaf_cycle': 'evergreen'}),
            ('node', {'emergency': 'fire_hydrant', 'ext:colour': 'red'}),
        ])

    def test_areas(self):
        root = self.check('areas', [
            ('relation', {'type': 'multipolygon', 'building': 'apartments', 'name': 'Court House'}),
            ('way', {'natural': 'wood', 'leaf_type': 'mixed'}),
            ('way', {'public_transport': 'shelter'}),
            ('way', {'highway': 'pedestrian', 'area': 'yes', 'surface': 'paving_stones', 'name': 'Plaza'}),
            ('way', {'highway': 'pedestrian', 'area': 'yes', 'foot': 'no'}),
        ])
        self.assertEqual([member.get('role') for member in root.iter('member')], ['outer', 'inner'])

    def test_lines(self):
        self.check('lines', [
            ('way', {'barrier': 'fence', 'ext:height': '2'}),
            ('way', {'natural': 'tree_row', 'leaf_type': 'broadleaved', 'leaf_cycle': 'deciduous'}),
            ('way', {'ext:public_transport': 'platform'}),
        ])

    def test_custom_features(self):
        # Tags are copied as they are; nothing records the source dataset.
        self.check('custom_features', [
            ('node', {'ext:kind': 'node'}),
            ('node', {'ext:kind': 'point'}),
            ('way', {'ext:kind': 'edge', 'foot': 'no'}),
            ('way', {'ext:kind': 'line'}),
            ('way', {'ext:kind': 'zone', 'foot': 'yes'}),
            ('way', {'ext:kind': 'polygon'}),
        ])

    async def test_custom_features_come_back_as_points_lines_and_polygons(self):
        # OSM cannot tell a custom node, edge or zone from a custom point, line or polygon.
        source = FIXTURES / 'osw' / 'custom_features.zip'
        actual, _ = await self.to_osw(self.to_osm(source))
        self.assertEqual(tagged(actual), tagged({
            dataset: [{'properties': properties} for properties in features]
            for dataset, features in {
                'points': [{'ext:kind': 'node'}, {'ext:kind': 'point'}],
                'lines': [{'ext:kind': 'edge', 'ext:foot': 'no'}, {'ext:kind': 'line'}],
                'polygons': [{'ext:kind': 'zone', 'ext:foot': 'yes'}, {'ext:kind': 'polygon'}],
            }.items()
        }))

    async def test_dataset_words_in_the_file_name_lose_nothing(self):
        source = FIXTURES / 'osw' / 'areas.zip'
        renamed = Path(self.workdir, 'renamed.zip')
        with zipfile.ZipFile(source) as original, zipfile.ZipFile(renamed, 'w') as archive:
            for name in original.namelist():
                archive.writestr(name.replace('areas.', 'polygons_and_zones.'), original.read(name))
        actual, _ = await self.to_osw(self.to_osm(renamed))
        self.assertEqual(tagged(actual), tagged(read_zip(source)))

    def test_schema_0_3_is_still_accepted(self):
        self.check('schema_0_3', [
            ('node', {**KERB, 'kerb': 'lowered'}),
            ('node', {'amenity': 'bench'}),
            ('way', {**SIDEWALK, 'surface': 'concrete'}),
            ('way', {'highway': 'primary', 'name': 'Old Rd'}),
        ])

    def test_invalid_roadside_fields_are_rejected(self):
        result = Formatter(
            workdir=self.workdir, file_path=str(FIXTURES / 'osw' / 'invalid_roadside_fields.zip'), prefix='bad',
        ).osw2osm()
        self.assertFalse(result.status)
        # An unsided field on a road, and a roadside field on a footway.
        self.assertIn("'bike_lane' was unexpected", result.error)
        self.assertIn("'bike_lane:left' was unexpected", result.error)

    async def test_every_file_comes_back_unchanged(self):
        """The 0.3 file comes back with the same features, as 0.4."""
        for path in OSW_FILES:
            if path.stem == 'custom_features':  # has its own test above
                continue
            with self.subTest(file=path.name):
                source = read_zip(path)
                actual, _ = await self.to_osw(self.to_osm(path, path.stem), f'{path.stem}_back')
                self.assertEqual(tagged(actual), tagged(source))
                self.assertEqual(
                    {name: len(features) for name, features in actual.items()},
                    {name: len(features) for name, features in source.items()},
                )


if __name__ == '__main__':
    unittest.main()
