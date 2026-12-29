"""
----------------------------------------------------------------------------------
AUTOMATIC BUTTON-UPGRADE GENERATOR FOR EGGWARS (PGM)
----------------------------------------------------------------------------------

Pure-stdlib Python tool (zero external dependencies) that:
1. Reads an EggWars PGM map.xml to find all base & global generator <point> regions:
   - team-{color}-generator-{material}-{num}
   - global-{material}-{num}
2. Scans the Anvil (.mca) region files in <map_dir>/region/ to locate the
   wall_sign (68), sign_post (63), or stone_button (77) attached to each generator.
3. Optionally converts all found signs into stone_buttons (77) with matching facing
   direction and removes orphaned Sign TileEntities (creating a region_backup first).
4. Generates complete, ready-to-use PGM XML for:
   - <variables>
   - <filters> (shared button-pressed, <offset>, looking-at target_x/y/z, spawner lvls)
   - <regions> (near-btn cuboids + all-generator-buttons union)
   - <actions> (upgrade actions, descending-order button triggers, single global pulse actionbar)
   - <spawners> (base + global generators)

USAGE:
    # Dry run (scan .mca files and report found signs/buttons without modifying files):
    python eggwars_button_generators.py EggWars/tiki --scan

    # Convert signs -> stone buttons in region/ (creates region_backup/) and output XML:
    python eggwars_button_generators.py EggWars/tiki --convert-signs --output EggWars/tiki/generated_generators.xml
----------------------------------------------------------------------------------
"""

import argparse
import io
import math
import os
import re
import shutil
import struct
import zlib
import xml.etree.ElementTree as ET

# --- MINELC EGGWARS GENERATOR CONFIG (from config.yml) ---
CONFIG = {
    'iron': {
        'base_default': 1,
        'global_default': 3,
        'item_mat': 'iron ingot',
        'label': 'Iron',
        'color': '`f',
        'levels': [
            {'lvl': 1, 'delay': '1s',    'price': 10, 'currency': 'iron ingot', 'cur_label': '`f10 Iron'},
            {'lvl': 2, 'delay': '0.75s', 'price': 20, 'currency': 'iron ingot', 'cur_label': '`f20 Iron'},
            {'lvl': 3, 'delay': '0.5s',  'price': 20, 'currency': 'gold ingot', 'cur_label': '`620 Gold'},
            {'lvl': 4, 'delay': '0.25s', 'price': 50, 'currency': 'gold ingot', 'cur_label': '`650 Gold'},
        ],
    },
    'gold': {
        'base_default': 1,
        'global_default': 3,
        'item_mat': 'gold ingot',
        'label': 'Gold',
        'color': '`6',
        'levels': [
            {'lvl': 1, 'delay': '5s',    'price': 5,  'currency': 'gold ingot', 'cur_label': '`65 Gold'},
            {'lvl': 2, 'delay': '3.5s',  'price': 20, 'currency': 'gold ingot', 'cur_label': '`620 Gold'},
            {'lvl': 3, 'delay': '2s',    'price': 10, 'currency': 'diamond',    'cur_label': '`b10 Diamonds'},
            {'lvl': 4, 'delay': '1s',    'price': 25, 'currency': 'diamond',    'cur_label': '`b25 Diamonds'},
        ],
    },
    'diamond': {
        'base_default': 0,
        'global_default': 3,
        'item_mat': 'diamond',
        'label': 'Diamond',
        'color': '`b',
        'levels': [
            {'lvl': 1, 'delay': '10s',   'price': 5,  'currency': 'diamond',    'cur_label': '`b5 Diamonds'},
            {'lvl': 2, 'delay': '5s',    'price': 10, 'currency': 'diamond',    'cur_label': '`b10 Diamonds'},
            {'lvl': 3, 'delay': '2.5s',  'price': 25, 'currency': 'diamond',    'cur_label': '`b25 Diamonds'},
        ],
    },
}

ROMAN = {0: '0', 1: 'I', 2: 'II', 3: 'III', 4: 'IV', 5: 'V'}

# Minecraft 1.8 Block IDs
BLOCK_SIGN_POST = 63
BLOCK_WALL_SIGN = 68
BLOCK_STONE_BUTTON = 77

# wall_sign (68) facing data -> stone_button (77) facing data
WALL_SIGN_TO_BUTTON_DATA = {
    2: 4,  # North (-Z)
    3: 3,  # South (+Z)
    4: 2,  # West (-X)
    5: 1,  # East (+X)
}

# ==============================================================================
# MINIMAL PURE-PYTHON NBT READER / WRITER (Minecraft 1.8 Anvil)
# ==============================================================================

TAG_END = 0
TAG_BYTE = 1
TAG_SHORT = 2
TAG_INT = 3
TAG_LONG = 4
TAG_FLOAT = 5
TAG_DOUBLE = 6
TAG_BYTE_ARRAY = 7
TAG_STRING = 8
TAG_LIST = 9
TAG_COMPOUND = 10
TAG_INT_ARRAY = 11


class NBTList:
    def __init__(self, elem_type, items):
        self.elem_type = elem_type
        self.items = items


class NBTValue:
    """Typed wrapper so we preserve exact NBT primitive types when re-serializing."""
    def __init__(self, tag_type, value):
        self.tag_type = tag_type
        self.value = value


def _read_str(buf):
    (length,) = struct.unpack('>H', buf.read(2))
    return buf.read(length).decode('utf-8', errors='replace')


def _write_str(buf, s):
    raw = s.encode('utf-8')
    buf.write(struct.pack('>H', len(raw)))
    buf.write(raw)


def _read_payload(buf, tag_type):
    if tag_type == TAG_BYTE:
        return NBTValue(TAG_BYTE, struct.unpack('>b', buf.read(1))[0])
    if tag_type == TAG_SHORT:
        return NBTValue(TAG_SHORT, struct.unpack('>h', buf.read(2))[0])
    if tag_type == TAG_INT:
        return NBTValue(TAG_INT, struct.unpack('>i', buf.read(4))[0])
    if tag_type == TAG_LONG:
        return NBTValue(TAG_LONG, struct.unpack('>q', buf.read(8))[0])
    if tag_type == TAG_FLOAT:
        return NBTValue(TAG_FLOAT, struct.unpack('>f', buf.read(4))[0])
    if tag_type == TAG_DOUBLE:
        return NBTValue(TAG_DOUBLE, struct.unpack('>d', buf.read(8))[0])
    if tag_type == TAG_BYTE_ARRAY:
        (length,) = struct.unpack('>i', buf.read(4))
        return NBTValue(TAG_BYTE_ARRAY, bytearray(buf.read(length)))
    if tag_type == TAG_STRING:
        return NBTValue(TAG_STRING, _read_str(buf))
    if tag_type == TAG_LIST:
        (elem_type, length) = struct.unpack('>bi', buf.read(5))
        items = [_read_payload(buf, elem_type) for _ in range(max(0, length))]
        return NBTList(elem_type, items)
    if tag_type == TAG_COMPOUND:
        d = {}
        while True:
            b = buf.read(1)
            if not b:
                break
            t = b[0]
            if t == TAG_END:
                break
            name = _read_str(buf)
            d[name] = _read_payload(buf, t)
        return d
    if tag_type == TAG_INT_ARRAY:
        (length,) = struct.unpack('>i', buf.read(4))
        vals = list(struct.unpack(f'>{length}i', buf.read(4 * length)))
        return NBTValue(TAG_INT_ARRAY, vals)
    raise ValueError(f'Unknown NBT tag type: {tag_type}')


def _write_payload(buf, val):
    if isinstance(val, dict):
        for k, v in val.items():
            if isinstance(v, dict):
                t = TAG_COMPOUND
            elif isinstance(v, NBTList):
                t = TAG_LIST
            else:
                t = v.tag_type
            buf.write(struct.pack('>B', t))
            _write_str(buf, k)
            _write_payload(buf, v)
        buf.write(b'\x00')
    elif isinstance(val, NBTList):
        buf.write(struct.pack('>bi', val.elem_type, len(val.items)))
        for item in val.items:
            _write_payload(buf, item)
    elif isinstance(val, NBTValue):
        t = val.tag_type
        if t == TAG_BYTE:
            buf.write(struct.pack('>b', val.value))
        elif t == TAG_SHORT:
            buf.write(struct.pack('>h', val.value))
        elif t == TAG_INT:
            buf.write(struct.pack('>i', val.value))
        elif t == TAG_LONG:
            buf.write(struct.pack('>q', val.value))
        elif t == TAG_FLOAT:
            buf.write(struct.pack('>f', val.value))
        elif t == TAG_DOUBLE:
            buf.write(struct.pack('>d', val.value))
        elif t == TAG_BYTE_ARRAY:
            buf.write(struct.pack('>i', len(val.value)))
            buf.write(bytes(val.value))
        elif t == TAG_STRING:
            _write_str(buf, val.value)
        elif t == TAG_INT_ARRAY:
            buf.write(struct.pack('>i', len(val.value)))
            buf.write(struct.pack(f'>{len(val.value)}i', *val.value))
        else:
            raise ValueError(f'Unsupported NBT type: {t}')


def parse_nbt(raw_bytes):
    buf = io.BytesIO(raw_bytes)
    t = buf.read(1)[0]
    assert t == TAG_COMPOUND
    root_name = _read_str(buf)
    root = _read_payload(buf, TAG_COMPOUND)
    return root_name, root


def dump_nbt(root_name, root):
    buf = io.BytesIO()
    buf.write(struct.pack('>B', TAG_COMPOUND))
    _write_str(buf, root_name)
    _write_payload(buf, root)
    return buf.getvalue()


# ==============================================================================
# ANVIL (.MCA) WORLD ACCESSOR
# ==============================================================================

class AnvilWorld:
    def __init__(self, region_dir):
        self.region_dir = region_dir
        self._regions = {}  # (rx, rz) -> {'chunks': {idx: (name, root) or None}, 'timestamps': [...], 'dirty': bool}

    def _region_path(self, rx, rz):
        return os.path.join(self.region_dir, f'r.{rx}.{rz}.mca')

    def _load_region(self, rx, rz):
        key = (rx, rz)
        if key in self._regions:
            return self._regions[key]

        path = self._region_path(rx, rz)
        if not os.path.exists(path):
            self._regions[key] = None
            return None

        with open(path, 'rb') as f:
            data = f.read()

        locations = struct.unpack('>1024I', data[0:4096])
        timestamps = list(struct.unpack('>1024I', data[4096:8192]))
        raw_chunks = [None] * 1024
        parsed_chunks = {}

        for idx, loc in enumerate(locations):
            offset = (loc >> 8) * 4096
            sectors = loc & 0xFF
            if offset == 0 or sectors == 0 or offset + 5 > len(data):
                continue
            length = struct.unpack('>I', data[offset:offset + 4])[0]
            comp_type = data[offset + 4]
            payload = data[offset + 5:offset + 4 + length]
            raw_chunks[idx] = (comp_type, payload)

        reg = {
            'path': path,
            'timestamps': timestamps,
            'raw_chunks': raw_chunks,
            'parsed_chunks': parsed_chunks,
            'dirty': False,
        }
        self._regions[key] = reg
        return reg

    def _get_chunk(self, cx, cz):
        rx, rz = cx >> 5, cz >> 5
        reg = self._load_region(rx, rz)
        if reg is None:
            return None, None
        idx = (cx & 31) + (cz & 31) * 32
        if idx in reg['parsed_chunks']:
            return reg, reg['parsed_chunks'][idx]
        raw = reg['raw_chunks'][idx]
        if raw is None:
            reg['parsed_chunks'][idx] = None
            return reg, None
        comp_type, payload = raw
        if comp_type == 2:
            nbt_bytes = zlib.decompress(payload)
        elif comp_type == 1:
            import gzip
            nbt_bytes = gzip.decompress(payload)
        else:
            raise ValueError(f'Unsupported chunk compression type {comp_type}')
        parsed = parse_nbt(nbt_bytes)
        reg['parsed_chunks'][idx] = parsed
        return reg, parsed

    def get_block(self, x, y, z):
        if y < 0 or y > 255:
            return 0, 0
        cx, cz = x >> 4, z >> 4
        _, chunk = self._get_chunk(cx, cz)
        if chunk is None:
            return 0, 0
        _, root = chunk
        level = root['Level']
        sy = y >> 4
        for sec in level['Sections'].items:
            if sec['Y'].value == sy:
                bx, by, bz = x & 15, y & 15, z & 15
                bidx = (by << 8) | (bz << 4) | bx
                block_id = sec['Blocks'].value[bidx]
                if 'Add' in sec:
                    add_byte = sec['Add'].value[bidx >> 1]
                    nibble = (add_byte & 0x0F) if (bidx & 1) == 0 else ((add_byte >> 4) & 0x0F)
                    block_id |= (nibble << 8)
                data_byte = sec['Data'].value[bidx >> 1]
                block_data = (data_byte & 0x0F) if (bidx & 1) == 0 else ((data_byte >> 4) & 0x0F)
                return block_id, block_data
        return 0, 0

    def set_block(self, x, y, z, block_id, block_data, remove_tile_entity=True):
        cx, cz = x >> 4, z >> 4
        reg, chunk = self._get_chunk(cx, cz)
        if chunk is None:
            raise RuntimeError(f'Chunk ({cx}, {cz}) not found for block ({x}, {y}, {z})')
        _, root = chunk
        level = root['Level']
        sy = y >> 4
        for sec in level['Sections'].items:
            if sec['Y'].value == sy:
                bx, by, bz = x & 15, y & 15, z & 15
                bidx = (by << 8) | (bz << 4) | bx
                sec['Blocks'].value[bidx] = block_id & 0xFF
                data_arr = sec['Data'].value
                cur = data_arr[bidx >> 1]
                if (bidx & 1) == 0:
                    data_arr[bidx >> 1] = (cur & 0xF0) | (block_data & 0x0F)
                else:
                    data_arr[bidx >> 1] = (cur & 0x0F) | ((block_data & 0x0F) << 4)
                break
        else:
            raise RuntimeError(f'Section Y={sy} not found for block ({x}, {y}, {z})')

        if remove_tile_entity and 'TileEntities' in level:
            te_list = level['TileEntities']
            te_list.items = [
                te for te in te_list.items
                if not (te['x'].value == x and te['y'].value == y and te['z'].value == z)
            ]

        idx = (cx & 31) + (cz & 31) * 32
        reg['raw_chunks'][idx] = (2, zlib.compress(dump_nbt(*chunk)))
        reg['dirty'] = True

    def save_all(self):
        saved = 0
        for reg in self._regions.values():
            if not reg or not reg['dirty']:
                continue
            locations = [0] * 1024
            body = bytearray()
            sector_cursor = 2  # sectors 0 and 1 are headers
            for idx in range(1024):
                raw = reg['raw_chunks'][idx]
                if raw is None:
                    continue
                comp_type, payload = raw
                chunk_len = len(payload) + 1
                entry = struct.pack('>IB', chunk_len, comp_type) + payload
                pad = (4096 - (len(entry) % 4096)) % 4096
                sectors = (len(entry) + pad) // 4096
                locations[idx] = (sector_cursor << 8) | sectors
                body.extend(entry)
                body.extend(b'\x00' * pad)
                sector_cursor += sectors

            header = struct.pack('>1024I', *locations) + struct.pack('>1024I', *reg['timestamps'])
            with open(reg['path'], 'wb') as f:
                f.write(header)
                f.write(body)
            reg['dirty'] = False
            saved += 1
        return saved


# ==============================================================================
# GENERATOR DISCOVERY & XML GENERATION
# ==============================================================================

def parse_generators_from_xml(map_xml_path):
    tree = ET.parse(map_xml_path)
    root = tree.getroot()
    team_pat = re.compile(r'^team-(.+)-generator-(.+)-(\d+)$')
    global_pat = re.compile(r'^global-(.+)-(\d+)$')

    generators = []
    for elem in root.iter('point'):
        rid = elem.attrib.get('id', '')
        coords_text = (elem.text or '').strip()
        if not coords_text:
            continue
        parts = [float(p.strip()) for p in coords_text.split(',')]
        gx, gy, gz = parts[0], parts[1], parts[2]

        m_team = team_pat.match(rid)
        if m_team:
            color, material, num = m_team.groups()
            if material in CONFIG:
                generators.append({
                    'kind': 'team',
                    'full_id': rid,
                    'slug': f'team_{color}_{material}_{num}',
                    'btn_slug': f'{color}-{material}-{num}',
                    'color': color,
                    'material': material,
                    'num': num,
                    'default_lvl': CONFIG[material]['base_default'],
                    'display_name': f"{CONFIG[material]['label']} Generator #{num}",
                    'pos': (gx, gy, gz),
                })
            continue

        m_glob = global_pat.match(rid)
        if m_glob:
            material, num = m_glob.groups()
            if material in CONFIG:
                generators.append({
                    'kind': 'global',
                    'full_id': rid,
                    'slug': f'global_{material}_{num}',
                    'btn_slug': f'global-{material}-{num}',
                    'color': 'global',
                    'material': material,
                    'num': num,
                    'default_lvl': CONFIG[material]['global_default'],
                    'display_name': f"Middle {CONFIG[material]['label']} Generator #{num}",
                    'pos': (gx, gy, gz),
                })

    generators.sort(key=lambda g: (0 if g['kind'] == 'team' else 1, g['color'], g['material'], int(g['num'])))
    return generators


def find_sign_or_button_near(world, gx, gy, gz, radius_xz=2, dy_min=-1, dy_max=2):
    bx0, by0, bz0 = math.floor(gx), math.floor(gy), math.floor(gz)
    candidates = []
    for dy in range(dy_min, dy_max + 1):
        for dx in range(-radius_xz, radius_xz + 1):
            for dz in range(-radius_xz, radius_xz + 1):
                x, y, z = bx0 + dx, by0 + dy, bz0 + dz
                bid, bdata = world.get_block(x, y, z)
                if bid in (BLOCK_WALL_SIGN, BLOCK_SIGN_POST, BLOCK_STONE_BUTTON):
                    dist2 = (x + 0.5 - gx) ** 2 + (y + 0.5 - gy) ** 2 + (z + 0.5 - gz) ** 2
                    candidates.append((dist2, x, y, z, bid, bdata))
    if not candidates:
        return None
    candidates.sort(key=lambda c: c[0])
    _, x, y, z, bid, bdata = candidates[0]
    return (x, y, z, bid, bdata)


def generate_xml_sections(generators):
    """Returns dict of XML strings for variables, filters, regions, actions, spawners."""
    # 1. VARIABLES
    var_lines = ['\t<!-- Auto-generated Generator Variables -->']
    for g in generators:
        var_lines.append(f'\t<variable id="{g["slug"]}" scope="match" default="{g["default_lvl"]}"/>')

    # 2. FILTERS
    flt_lines = [
        '\t<!-- Auto-generated Button & Spawner Filters -->',
        '\t<any id="button-pressed">',
        '\t\t<material>stone button:8</material>',
        '\t\t<material>stone button:9</material>',
        '\t\t<material>stone button:10</material>',
        '\t\t<material>stone button:11</material>',
        '\t\t<material>stone button:12</material>',
        '\t\t<material>stone button:13</material>',
        '\t</any>',
    ]
    for g in generators:
        cfg = CONFIG[g['material']]
        slug = g['slug']
        bslug = g['btn_slug']
        # Level 0 filter if generator can start broken
        if g['default_lvl'] == 0:
            flt_lines.append(f'\t<variable id="spawner-{slug}-lvl0" var="{slug}">0</variable>')
        for lvl_data in cfg['levels']:
            lvl = lvl_data['lvl']
            flt_lines.append(f'\t<variable id="spawner-{slug}-lvl{lvl}" var="{slug}">{lvl}</variable>')

        if g.get('button'):
            bx, by, bz = g['button']
            flt_lines.append(f'\t<offset id="btn-{bslug}-pressed" vector="{bx},{by},{bz}" filter="button-pressed"/>')
            flt_lines.append(f'\t<all id="looking-at-btn-{bslug}">')
            flt_lines.append(f'\t\t<variable scope="player" value="player.target_x">{bx}</variable>')
            flt_lines.append(f'\t\t<variable scope="player" value="player.target_y">{by}</variable>')
            flt_lines.append(f'\t\t<variable scope="player" value="player.target_z">{bz}</variable>')
            flt_lines.append('\t</all>')

    # 3. REGIONS (proximity cuboids + union)
    reg_lines = ['\t<!-- Auto-generated Generator Proximity Regions -->']
    union_refs = []
    for g in generators:
        if not g.get('button'):
            continue
        bx, by, bz = g['button']
        bslug = g['btn_slug']
        reg_lines.append(
            f'\t<cuboid id="near-btn-{bslug}" min="{bx - 2},{by - 1},{bz - 2}" max="{bx + 3},{by + 2},{bz + 3}"/>'
        )
        union_refs.append(f'\t\t<region id="near-btn-{bslug}"/>')
    reg_lines.append('\t<union id="all-generator-buttons">')
    reg_lines.extend(union_refs)
    reg_lines.append('\t</union>')

    # 4. ACTIONS (upgrade actions + button triggers + single global pulse actionbar)
    act_lines = ['\t<!-- Auto-generated Generator Upgrade Actions & Button Triggers -->']
    for g in generators:
        if not g.get('button'):
            continue
        cfg = CONFIG[g['material']]
        slug = g['slug']
        bslug = g['btn_slug']
        dname = g['display_name']
        col = cfg['color']
        levels = cfg['levels']
        max_lvl = levels[-1]['lvl']
        max_rom = ROMAN[max_lvl]

        # Trigger on button press (descending order so 1 click never chains two upgrades)
        act_lines.append(f'\t<trigger scope="player" filter="btn-{bslug}-pressed">')
        act_lines.append(f'\t\t<action filter="looking-at-btn-{bslug}">')
        # Already max level
        act_lines.append(f'\t\t\t<action filter="spawner-{slug}-lvl{max_lvl}">')
        act_lines.append(f'\t\t\t\t<message actionbar="{col}`l{dname}: `a`lMAX LEVEL ({max_rom})"/>')
        act_lines.append('\t\t\t\t<sound key="entity.villager.no" volume="1" pitch="1"/>')
        act_lines.append('\t\t\t</action>')

        # Upgrades from highest to lowest
        for lvl_data in reversed(levels):
            target_lvl = lvl_data['lvl']
            prev_lvl = target_lvl - 1
            if prev_lvl < g['default_lvl']:
                continue
            rom = ROMAN[target_lvl]
            price = lvl_data['price']
            currency = lvl_data['currency']
            cur_label = lvl_data['cur_label']
            verb = 'Activated' if target_lvl == 1 else 'Upgraded'
            act_lines.append(f'\t\t\t<action filter="spawner-{slug}-lvl{prev_lvl}">')
            act_lines.append(f'\t\t\t\t<take-payment currency="{currency}" price="{price}">')
            act_lines.append('\t\t\t\t\t<success-action>')
            act_lines.append(f'\t\t\t\t\t\t<set var="{slug}" value="{target_lvl}"/>')
            act_lines.append('\t\t\t\t\t\t<sound preset="ALERT" volume="1" pitch="1.6"/>')
            act_lines.append(f'\t\t\t\t\t\t<message actionbar="`a{verb} {col}`l{dname} `ato `f`lLevel {rom}`a!"/>')
            act_lines.append(f'\t\t\t\t\t\t<message text="`7{verb} {col}`l{dname}`7 to `fLevel {rom}`7."/>')
            act_lines.append('\t\t\t\t\t</success-action>')
            act_lines.append('\t\t\t\t\t<fail-action>')
            act_lines.append(f'\t\t\t\t\t\t<message actionbar="`cNeed {cur_label} `cto upgrade {dname} to Level {rom}!"/>')
            act_lines.append('\t\t\t\t\t\t<sound key="entity.villager.no" volume="1" pitch="1"/>')
            act_lines.append('\t\t\t\t\t</fail-action>')
            act_lines.append('\t\t\t\t</take-payment>')
            act_lines.append('\t\t\t</action>')

        act_lines.append('\t\t</action>')
        act_lines.append('\t</trigger>')

    # Single global pulse for actionbar across all generators
    act_lines.append('\t<!-- Single global pulse for Generator Actionbar HUD -->')
    act_lines.append('\t<trigger scope="player">')
    act_lines.append('\t\t<filter>')
    act_lines.append('\t\t\t<pulse period="1.5s" duration="0.1s" filter="all-generator-buttons"/>')
    act_lines.append('\t\t</filter>')
    act_lines.append('\t\t<action>')
    for g in generators:
        if not g.get('button'):
            continue
        cfg = CONFIG[g['material']]
        slug = g['slug']
        bslug = g['btn_slug']
        dname = g['display_name']
        col = cfg['color']
        levels = cfg['levels']
        max_lvl = levels[-1]['lvl']
        max_rom = ROMAN[max_lvl]

        act_lines.append(f'\t\t\t<action filter="all(near-btn-{bslug}, not(btn-{bslug}-pressed))">')
        if g['default_lvl'] == 0:
            lvl1 = levels[0]
            act_lines.append(f'\t\t\t\t<action filter="spawner-{slug}-lvl0">')
            act_lines.append(
                f'\t\t\t\t\t<message actionbar="{col}`l{dname} `8| `cBroken `8| `ePress button: {lvl1["cur_label"]} `7(Lv. 1)"/>'
            )
            act_lines.append('\t\t\t\t</action>')
        for i, lvl_data in enumerate(levels):
            lvl = lvl_data['lvl']
            if lvl < g['default_lvl']:
                continue
            act_lines.append(f'\t\t\t\t<action filter="spawner-{slug}-lvl{lvl}">')
            if lvl == max_lvl:
                act_lines.append(f'\t\t\t\t\t<message actionbar="{col}`l{dname} `8| `a`lMAX LEVEL ({max_rom})"/>')
            else:
                nxt = levels[i + 1]
                act_lines.append(
                    f'\t\t\t\t\t<message actionbar="{col}`l{dname} `8| `7Lv. {lvl} `8| `ePress button: {nxt["cur_label"]} `7(Lv. {nxt["lvl"]})"/>'
                )
            act_lines.append('\t\t\t\t</action>')
        act_lines.append('\t\t\t</action>')
    act_lines.append('\t\t</action>')
    act_lines.append('\t</trigger>')

    # 5. SPAWNERS
    spw_lines = ['\t<!-- Auto-generated Resource Spawners (Bases + Middle) -->']
    for g in generators:
        cfg = CONFIG[g['material']]
        slug = g['slug']
        item_mat = cfg['item_mat']
        for lvl_data in cfg['levels']:
            lvl = lvl_data['lvl']
            if lvl < g['default_lvl']:
                continue
            delay = lvl_data['delay']
            spw_lines.append(f'\t<spawner spawn-region="{g["full_id"]}" delay="{delay}" filter="spawner-{slug}-lvl{lvl}">')
            spw_lines.append(f'\t\t<item amount="1" material="{item_mat}"/>')
            spw_lines.append('\t</spawner>')

    return {
        'variables': '\n'.join(var_lines),
        'filters': '\n'.join(flt_lines),
        'regions': '\n'.join(reg_lines),
        'actions': '\n'.join(act_lines),
        'spawners': '\n'.join(spw_lines),
    }


def main():
    parser = argparse.ArgumentParser(description='EggWars Button-Upgrade Generator for PGM')
    parser.add_argument('map_dir', help='Path to the PGM map folder (containing map.xml and region/)')
    parser.add_argument('--scan', action='store_true', help='Dry run: only scan .mca files and report matches')
    parser.add_argument('--convert-signs', action='store_true', help='Convert found signs to stone_button in region/')
    parser.add_argument('--output', help='Write generated XML sections to a file')
    args = parser.parse_args()

    map_xml = os.path.join(args.map_dir, 'map.xml')
    region_dir = os.path.join(args.map_dir, 'region')

    generators = parse_generators_from_xml(map_xml)
    print(f'Found {len(generators)} generators in {map_xml}')

    world = AnvilWorld(region_dir)
    found_signs = 0
    found_buttons = 0
    missing = []

    for g in generators:
        gx, gy, gz = g['pos']
        res = find_sign_or_button_near(world, gx, gy, gz)
        if res is None:
            missing.append(g)
            print(f'  [MISSING] {g["full_id"]} @ ({gx}, {gy}, {gz}) -> no sign or button found!')
            continue
        x, y, z, bid, bdata = res
        g['button'] = (x, y, z)
        g['orig_block'] = (bid, bdata)
        if bid == BLOCK_STONE_BUTTON:
            found_buttons += 1
            status = f'stone_button (data={bdata})'
        elif bid == BLOCK_WALL_SIGN:
            found_signs += 1
            new_data = WALL_SIGN_TO_BUTTON_DATA.get(bdata, 1)
            status = f'wall_sign (data={bdata} -> button data={new_data})'
        else:
            found_signs += 1
            status = f'sign_post (data={bdata} -> button data=5)'
        print(f'  [OK] {g["full_id"]:34s} -> ({x:4d}, {y:3d}, {z:4d})  {status}')

    print(f'\nSummary: {found_signs} signs, {found_buttons} existing buttons, {len(missing)} missing.')

    if args.convert_signs and not args.scan:
        backup_dir = os.path.join(args.map_dir, 'region_backup')
        if not os.path.exists(backup_dir):
            shutil.copytree(region_dir, backup_dir)
            print(f'Created backup at {backup_dir}')
        converted = 0
        for g in generators:
            if not g.get('button'):
                continue
            x, y, z = g['button']
            bid, bdata = g['orig_block']
            if bid == BLOCK_WALL_SIGN:
                new_data = WALL_SIGN_TO_BUTTON_DATA.get(bdata, 1)
                world.set_block(x, y, z, BLOCK_STONE_BUTTON, new_data, remove_tile_entity=True)
                converted += 1
            elif bid == BLOCK_SIGN_POST:
                world.set_block(x, y, z, BLOCK_STONE_BUTTON, 5, remove_tile_entity=True)
                converted += 1
        saved = world.save_all()
        print(f'Converted {converted} signs -> stone_button across {saved} .mca files.')

    if args.output:
        sections = generate_xml_sections(generators)
        with open(args.output, 'w', encoding='utf-8') as f:
            for name, content in sections.items():
                f.write(f'<!-- ==================== {name.upper()} ==================== -->\n')
                f.write(content)
                f.write('\n\n')
        print(f'Wrote generated XML sections to {args.output}')


if __name__ == '__main__':
    main()
