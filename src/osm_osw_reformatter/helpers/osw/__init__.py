import gc
import os
import json
import zipfile
import asyncio
from typing import List
from pathlib import Path
from python_osw_validation.extracted_data_validator import dataset_key_for_filename
from ...config import FormatterConfig
from ...serializer.geometry_cleanup import clean_feature_geometry
from ...serializer.osm.osm_graph import OSMGraph
from ...serializer.counters import WayCounter, NodeCounter, PointCounter, LineCounter, ZoneCounter, PolygonCounter
from ...serializer.osw.osw_normalizer import OSWWayNormalizer, OSWNodeNormalizer, OSWPointNormalizer, OSWLineNormalizer, \
    OSWZoneNormalizer, OSWPolygonNormalizer, DATASET_TAG, is_custom_feature


class OSWHelper:
    @staticmethod
    def osw_way_filter(tags):
        normalizer = OSWWayNormalizer(tags)
        return normalizer.filter()

    @staticmethod
    def osw_node_filter(tags):
        normalizer = OSWNodeNormalizer(tags)
        return normalizer.filter()

    @staticmethod
    def osw_point_filter(tags):
        normalizer = OSWPointNormalizer(tags)
        return normalizer.filter()

    @staticmethod
    def osw_line_filter(tags):
        normalizer = OSWLineNormalizer(tags)
        return normalizer.filter()

    @staticmethod
    def osw_zone_filter(tags):
        normalizer = OSWZoneNormalizer(tags)
        return normalizer.filter()

    @staticmethod
    def osw_polygon_filter(tags):
        normalizer = OSWPolygonNormalizer(tags)
        return normalizer.filter()

    @staticmethod
    async def count_ways(osm_file_path: str):
        loop = asyncio.get_event_loop()
        way_counter = WayCounter()
        await loop.run_in_executor(None, way_counter.apply_file, osm_file_path)
        return way_counter.count

    @staticmethod
    async def count_nodes(osm_file_path: str):
        loop = asyncio.get_event_loop()
        node_counter = NodeCounter()
        await loop.run_in_executor(None, node_counter.apply_file, osm_file_path)
        return node_counter.count

    @staticmethod
    async def count_points(osm_file_path: str):
        loop = asyncio.get_event_loop()
        point_counter = PointCounter()
        await loop.run_in_executor(None, point_counter.apply_file, osm_file_path)
        return point_counter.count

    @staticmethod
    async def count_lines(osm_file_path: str):
        loop = asyncio.get_event_loop()
        line_counter = LineCounter()
        await loop.run_in_executor(None, line_counter.apply_file, osm_file_path)
        return line_counter.count

    @staticmethod
    async def count_zones(osm_file_path: str):
        loop = asyncio.get_event_loop()
        zone_counter = ZoneCounter()
        await loop.run_in_executor(None, zone_counter.apply_file, osm_file_path)
        return zone_counter.count

    @staticmethod
    async def count_polygons(osm_file_path: str):
        loop = asyncio.get_event_loop()
        polygon_counter = PolygonCounter()
        await loop.run_in_executor(None, polygon_counter.apply_file, osm_file_path)
        return polygon_counter.count

    @staticmethod
    async def count_entities(osm_file_path: str, counter_class):
        loop = asyncio.get_event_loop()
        counter = counter_class()
        await loop.run_in_executor(None, counter.apply_file, osm_file_path)
        return counter.count

    @staticmethod
    async def get_osm_graph(osm_file_path: str, config: FormatterConfig = None):
        loop = asyncio.get_event_loop()
        OG = await loop.run_in_executor(
            None,
            lambda: OSMGraph.from_osm_file(
                osm_file_path,
                OSWHelper.osw_way_filter,
                OSWHelper.osw_node_filter,
                OSWHelper.osw_point_filter,
                OSWHelper.osw_line_filter,
                OSWHelper.osw_zone_filter,
                OSWHelper.osw_polygon_filter,
                config=config,
            )
        )

        gc.collect()

        return OG

    @staticmethod
    def unzip(zip_file: str, output: str):
        with zipfile.ZipFile(zip_file, 'r') as zip_ref:
            zip_ref.extractall(output)
            extracted_files = zip_ref.namelist()
            datasets = ['nodes', 'edges', 'points', 'lines', 'zones', 'polygons']
            named, unrecognised = {}, []

            for extracted_file in extracted_files:
                basename = Path(extracted_file).name
                if '__MACOSX' in extracted_file or extracted_file.endswith('/'):
                    continue
                dataset = dataset_key_for_filename(basename)
                if dataset is not None:
                    named[dataset] = f'{output}/{extracted_file}'
                elif Path(basename).suffix.lower() in ('', '.geojson'):
                    unrecognised.append((basename.lower(), f'{output}/{extracted_file}'))

            # Names the validator does not accept, such as `my_nodes.geojson`,
            # only get here when input validation is off. They may fill a gap but
            # never replace a file that is named for its dataset.
            for dataset in datasets:
                for basename, location in unrecognised:
                    if dataset not in named and dataset in basename:
                        named[dataset] = location

            # Keep a fixed order, whatever order the zip lists its files in.
            file_locations = {dataset: named[dataset] for dataset in datasets if dataset in named}

            gc.collect()
            return file_locations

    @staticmethod
    def merge(osm_files: object, output: str, prefix: str, config: FormatterConfig = None):
        config = config or FormatterConfig()
        fc = {'type': 'FeatureCollection', 'features': []}
        nodes = []
        referenced_nodes = set()
        for file, location in osm_files.items():
            geojson_path = Path(location)
            if geojson_path.exists():
                with open(geojson_path) as f:
                    region_fc = json.load(f)
                    for index, feature in enumerate(region_fc['features']):
                        cleaned_feature = clean_feature_geometry(
                            feature,
                            collapsed_to_point=True,
                            allow_zero_length_lines=(
                                config.allow_zero_length_lines
                                and file in {"edges", "lines"}
                            ),
                        )
                        if cleaned_feature is None:
                            feature_id = feature.get("properties", {}).get("_id", index)
                            print(
                                f"Skipped zero-length geometry in '{file}' "
                                f"for feature '{feature_id}'."
                            )
                            continue
                        fc['features'].append(cleaned_feature)

                        properties = cleaned_feature.get('properties') or {}
                        geometry_type = (cleaned_feature.get('geometry') or {}).get('type')
                        referenced_nodes.update(
                            properties[key] for key in ('_u_id', '_v_id') if properties.get(key)
                        )
                        referenced_nodes.update(properties.get('_w_id') or [])
                        if file == 'nodes':
                            nodes.append(properties)
                        elif (file, geometry_type) in {('edges', 'LineString'), ('zones', 'Polygon')}:
                            if is_custom_feature(file, properties):
                                properties[DATASET_TAG] = file
                os.remove(geojson_path)
        # A node on an edge or zone is recognised by its place in the network.
        for properties in nodes:
            if properties.get('_id') not in referenced_nodes and is_custom_feature('nodes', properties):
                properties[DATASET_TAG] = 'nodes'

        output_path = Path(output, f'{prefix}.graph.all.geojson')
        with open(output_path, 'w') as f:
            json.dump(fc, f)

        del f
        gc.collect()

        return str(output_path)

    @classmethod
    async def simplify_og(cls, og):
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, og.simplify)

    @classmethod
    async def construct_geometries(cls, og, config: FormatterConfig = None):
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: og.construct_geometries(config=config),
        )

    @classmethod
    async def write_og(cls, workdir: str, filename: str, og, config: FormatterConfig = None) -> List[str]:
        loop = asyncio.get_event_loop()
        points_path = Path(workdir, f'{filename}.graph.points.geojson')
        nodes_path = Path(workdir, f'{filename}.graph.nodes.geojson')
        edges_path = Path(workdir, f'{filename}.graph.edges.geojson')
        lines_path = Path(workdir, f'{filename}.graph.lines.geojson')
        zones_path = Path(workdir, f'{filename}.graph.zones.geojson')
        polygons_path = Path(workdir, f'{filename}.graph.polygons.geojson')
        await loop.run_in_executor(
            None,
            lambda: og.to_geojson(
                nodes_path, edges_path, points_path, lines_path, zones_path,
                polygons_path, config=config,
            ),
        )
        # for the fi
        pot_gen_files = [str(nodes_path), str(edges_path), str(points_path), str(lines_path), str(zones_path),
                         str(polygons_path)]
        generated_files = [file for file in pot_gen_files if os.path.exists(file)]
        del og
        gc.collect()
        return generated_files
