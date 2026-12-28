"""
----------------------------------------------------------------------------------
BASE UPGRADES GENERATOR FOR EGGWARS (PGM)
----------------------------------------------------------------------------------
This script reads your 'map.xml' and generates the upgrade logic based on 
physical base regions.

Instructions:
1. Run this script.
2. Paste the generated sections into your XML according to the section.
3. Fill in the <cuboid> coordinates for each team's base in the <regions> section.
----------------------------------------------------------------------------------
"""

import xml.etree.ElementTree as ET
import re

# Configuration (Costs and Delays)
CONFIG = {
    'iron': {
        'default': 1,
        'item_mat': 'iron ingot',
        'format_name': "`7`lIron Spawner #{num}: {rom}",
        'color': 'white',
        'levels': [
            {'lvl': 1, 'delay': '1s',    'price': None, 'currency': None},
            {'lvl': 2, 'delay': '0.75s', 'price': 20,   'currency': 'iron ingot'},
            {'lvl': 3, 'delay': '0.5s',  'price': 20,   'currency': 'gold ingot'},
            {'lvl': 4, 'delay': '0.25s', 'price': 50,   'currency': 'gold ingot'}
        ]
    },
    'gold': {
        'default': 1,
        'item_mat': 'gold ingot',
        'format_name': "`6`lGold Spawner: {rom}",
        'color': 'yellow',
        'levels': [
            {'lvl': 1, 'delay': '5s',    'price': None, 'currency': None},
            {'lvl': 2, 'delay': '3.5s',  'price': 20,   'currency': 'gold ingot'},
            {'lvl': 3, 'delay': '2s',    'price': 10,   'currency': 'diamond'},
            {'lvl': 4, 'delay': '1s',    'price': 25,   'currency': 'diamond'}
        ]
    },
    'diamond': {
        'default': 0,
        'item_mat': 'diamond',
        'format_name': "`b`lDiamond Spawner: {rom}",
        'color': 'aqua',
        'levels': [
            {'lvl': 1, 'delay': '10s',   'price': 5,    'currency': 'diamond'},
            {'lvl': 2, 'delay': '5s',    'price': 20,   'currency': 'diamond'},
            {'lvl': 3, 'delay': '2.5s',  'price': 10,   'currency': 'diamond'}
        ]
    }
}

def to_roman(num):
    return ["0", "I", "II", "III", "IV", "V", "VI"][num]

def generar_xml_bases(archivo_mapa):
    try:
        tree = ET.parse(archivo_mapa)
        root = tree.getroot()
        patron = re.compile(r"^team-(.+)-generator-(.+)-(\d+)$")
        
        generadores = []
        bases_colors = set()

        for elem in root.iter():
            if 'id' in elem.attrib:
                region_id = elem.attrib['id']
                match = patron.match(region_id)
                if match:
                    color, material, num = match.groups()
                    if material in CONFIG:
                        generadores.append({
                            'full_id': region_id,
                            'color': color,
                            'material': material,
                            'num': num
                        })
                        bases_colors.add(color)

        if not generadores:
            print("No generators found.")
            return

        generadores.sort(key=lambda x: (x['color'], x['material'], x['num']))

        print(f"\n")

        # 1. REGIONS
        print("")
        print("")
        print("------------------ Regions:")
        for color in sorted(bases_colors):
            print(f'    <cuboid id="team-{color}-base" min="0,0,0" max="0,0,0"/>')

        # 2. GLOBAL VARIABLES (scope="match")
        print("\n")
        print("------------------ Global variables:")
        for gen in generadores:
            default_val = CONFIG[gen['material']]['default']
            var_id = f"team_{gen['color']}_{gen['material']}_{gen['num']}"
            print(f'    <variable id="{var_id}" scope="match" default="{default_val}"/>')

        # 3. FILTERS
        print("\n")
        print("------------------ Filters:")
        
        for gen in generadores:
            var_id = f"team_{gen['color']}_{gen['material']}_{gen['num']}"
            region_id = f"team-{gen['color']}-base"
            config = CONFIG[gen['material']]
            
            # Spawner filters
            for lvl_data in config['levels']:
                lvl = lvl_data['lvl']
                filter_spawner_id = f"spawner-{var_id}-lvl{lvl}"
                print(f'    <variable id="{filter_spawner_id}" var="{var_id}">{lvl}</variable>')

            # Shop filters (Requires being in the region + previous level)
            for lvl_data in config['levels']:
                lvl = lvl_data['lvl']
                if lvl_data['price'] is not None:
                    filter_shop_id = f"shop-{var_id}-lvl{lvl}"
                    required_lvl = lvl - 1
                    print(f'    <all id="{filter_shop_id}">')
                    print(f'        <region id="{region_id}"/>')
                    print(f'        <variable var="{var_id}">{required_lvl}</variable>')
                    print(f'    </all>')

        # 4. ACTIONS
        print("\n")
        print("------------------ Actions:")
        for gen in generadores:
            var_id = f"team_{gen['color']}_{gen['material']}_{gen['num']}"
            config = CONFIG[gen['material']]
            mat_name = gen['material'].capitalize()

            for lvl_data in config['levels']:
                lvl = lvl_data['lvl']
                if lvl_data['price'] is not None:
                    action_id = f"upg-{var_id}-lvl{lvl}"
                    print(f'    <action id="{action_id}" scope="player">')
                    print(f'        <message text="`7This team\'s base `f`l{mat_name} Generator #{gen["num"]}`7 was upgraded to `fLevel {lvl}`7."/>')
                    print(f'        <set var="{var_id}" value="{lvl}"/>')
                    print(f'        <sound key="entity.player.levelup" volume="1" pitch="1"/>')
                    print(f'    </action>')

        # 5. SPAWNERS
        print("\n")
        print("------------------ Spawners:")
        for gen in generadores:
            var_id = f"team_{gen['color']}_{gen['material']}_{gen['num']}"
            config = CONFIG[gen['material']]
            item_mat = config['item_mat']
            
            for lvl_data in config['levels']:
                lvl = lvl_data['lvl']
                delay = lvl_data['delay']
                filter_spawner_id = f"spawner-{var_id}-lvl{lvl}"
                print(f'    <spawner spawn-region="{gen["full_id"]}" delay="{delay}" filter="{filter_spawner_id}">')
                print(f'        <item amount="1" material="{item_mat}"/>')
                print(f'    </spawner>')

        # 6. SHOP
        print("\n")
        print("------------------ Shop:")
        for gen in generadores:
            var_id = f"team_{gen['color']}_{gen['material']}_{gen['num']}"
            config = CONFIG[gen['material']]
            
            for lvl_data in config['levels']:
                if lvl_data['price'] is not None:
                    lvl = lvl_data['lvl']
                    rom = to_roman(lvl)
                    name = config['format_name'].format(num=gen['num'], rom=rom)
                    
                    action_id = f"upg-{var_id}-lvl{lvl}"
                    filter_shop_id = f"shop-{var_id}-lvl{lvl}"
                    
                    print(f'    <item material="{config["item_mat"]}" name="{name}" price="{lvl_data["price"]}" currency="{lvl_data["currency"]}" action="{action_id}" filter="{filter_shop_id}"/>')

    except Exception as e:
        print(f"Error processing file: {e}")

if __name__ == "__main__":
    generar_xml_bases('map.xml')