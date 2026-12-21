"""Reviewed Pokémon main-series game and regional Pokédex catalogue.

Game releases are separate selectable collections. Regional Pokédexes are
tracked independently; National Pokédexes are intentionally excluded.
Trading eligibility is separate from collection tracking: older titles remain
available for Pokédex progress but cannot host or receive new trade listings.
Optional DLC Pokédexes only enter a trainer's aggregate denominator after
the trainer starts tracking entries in that DLC dex.
"""
from .module import PokemonModule

# game_id, display name, PokéAPI Pokédex IDs, embed color
APPROVED_POKEMON_GAMES = [
    # Generation I
    ("pokemon-red", "Pokémon Red", (2,), 0xC94B4B),
    ("pokemon-blue", "Pokémon Blue", (2,), 0x4169B1),
    ("pokemon-yellow", "Pokémon Yellow", (2,), 0xE3C342),
    # Generation II
    ("pokemon-gold", "Pokémon Gold", (3,), 0xC9A227),
    ("pokemon-silver", "Pokémon Silver", (3,), 0x9AA7B2),
    ("pokemon-crystal", "Pokémon Crystal", (3,), 0x55AFC2),
    # Generation III
    ("pokemon-ruby", "Pokémon Ruby", (4,), 0xB52B43),
    ("pokemon-sapphire", "Pokémon Sapphire", (4,), 0x3478B8),
    ("pokemon-emerald", "Pokémon Emerald", (4,), 0x36A879),
    ("pokemon-firered", "Pokémon FireRed", (2,), 0xD94A3A),
    ("pokemon-leafgreen", "Pokémon LeafGreen", (2,), 0x5B9A58),
    # Generation IV
    ("pokemon-diamond", "Pokémon Diamond", (5,), 0x75A8D5),
    ("pokemon-pearl", "Pokémon Pearl", (5,), 0xD58DAA),
    ("pokemon-platinum", "Pokémon Platinum", (6,), 0x8796A5),
    ("pokemon-heartgold", "Pokémon HeartGold", (7,), 0xD2A72E),
    ("pokemon-soulsilver", "Pokémon SoulSilver", (7,), 0x9CA9B5),
    # Generation V
    ("pokemon-black", "Pokémon Black", (8,), 0x41464D),
    ("pokemon-white", "Pokémon White", (8,), 0xD9DDE2),
    ("pokemon-black-2", "Pokémon Black 2", (9,), 0x343B46),
    ("pokemon-white-2", "Pokémon White 2", (9,), 0xAEB8C4),
    # Generation VI
    ("pokemon-x", "Pokémon X", (12, 13, 14), 0x3977B8),
    ("pokemon-y", "Pokémon Y", (12, 13, 14), 0xA84455),
    ("pokemon-omega-ruby", "Pokémon Omega Ruby", (15,), 0xC3424B),
    ("pokemon-alpha-sapphire", "Pokémon Alpha Sapphire", (15,), 0x3C80C4),
    # Generation VII
    ("pokemon-sun", "Pokémon Sun", (16,), 0xE58A35),
    ("pokemon-moon", "Pokémon Moon", (16,), 0x5966A8),
    ("pokemon-ultra-sun", "Pokémon Ultra Sun", (21,), 0xD86B32),
    ("pokemon-ultra-moon", "Pokémon Ultra Moon", (21,), 0x55518F),
    ("pokemon-lets-go-pikachu", "Let's Go, Pikachu!", (26,), 0xF5C542),
    ("pokemon-lets-go-eevee", "Let's Go, Eevee!", (26,), 0xA8794A),
    # Generation VIII
    ("pokemon-sword", "Pokémon Sword", (27,), 0x38A8D8),
    ("pokemon-shield", "Pokémon Shield", (27,), 0xD94A72),
    ("pokemon-brilliant-diamond", "Pokémon Brilliant Diamond", (5,), 0x6C9BCB),
    ("pokemon-shining-pearl", "Pokémon Shining Pearl", (5,), 0xC58AA8),
    ("pokemon-legends-arceus", "Pokémon Legends: Arceus", (30,), 0x6B8E9B),
    # Generation IX
    ("pokemon-scarlet", "Pokémon Scarlet", (31,), 0xD83A45),
    ("pokemon-violet", "Pokémon Violet", (31,), 0x7546B8),
    ("pokemon-legends-za", "Pokémon Legends: Z-A", ("lumiose-city",), 0x39A96B),
]

# Games available for actual server trading. Earlier titles remain selectable
# for collection tracking, but cannot create or receive new trade listings.
TRADING_ENABLED_GAME_IDS = {
    "pokemon-lets-go-pikachu",
    "pokemon-lets-go-eevee",
    "pokemon-sword",
    "pokemon-shield",
    "pokemon-brilliant-diamond",
    "pokemon-shining-pearl",
    "pokemon-legends-arceus",
    "pokemon-scarlet",
    "pokemon-violet",
    "pokemon-legends-za",
}

def _dex(dex_id, name, api_id, optional=False):
    return {"id": dex_id, "name": name, "api_id": api_id, "optional": optional}

# Explicit regional / subregional Pokédex definitions. No National Dex targets.
GAME_POKEDEXES = {}
for game_id, _, pokedex_ids, _ in APPROVED_POKEMON_GAMES:
    GAME_POKEDEXES[game_id] = (
        _dex("main", "Regional Pokédex", pokedex_ids[0]),
    )

# Kalos has three separate regional Pokédexes.
for game_id in ("pokemon-x", "pokemon-y"):
    GAME_POKEDEXES[game_id] = (
        _dex("central-kalos", "Central Kalos Pokédex", 12),
        _dex("coastal-kalos", "Coastal Kalos Pokédex", 13),
        _dex("mountain-kalos", "Mountain Kalos Pokédex", 14),
    )

# Sun / Moon and Ultra Sun / Ultra Moon each use one full Alola Pokédex.
# PokéAPI 16 is the 302-entry Alola Dex; 21 is the 403-entry updated Alola Dex.
for game_id in ("pokemon-sun", "pokemon-moon"):
    GAME_POKEDEXES[game_id] = (
        _dex("alola", "Alola Pokédex", 16),
    )
for game_id in ("pokemon-ultra-sun", "pokemon-ultra-moon"):
    GAME_POKEDEXES[game_id] = (
        _dex("alola", "Alola Pokédex", 21),
    )

# Sword / Shield expansion Pokédexes are optional.
for game_id in ("pokemon-sword", "pokemon-shield"):
    GAME_POKEDEXES[game_id] = (
        _dex("galar", "Galar Pokédex", 27),
        _dex("isle-of-armor", "Isle of Armor Pokédex", 28, True),
        _dex("crown-tundra", "Crown Tundra Pokédex", 29, True),
    )

# Scarlet / Violet expansion Pokédexes are optional.
for game_id in ("pokemon-scarlet", "pokemon-violet"):
    GAME_POKEDEXES[game_id] = (
        _dex("paldea", "Paldea Pokédex", 31),
        _dex("kitakami", "Kitakami Pokédex (The Teal Mask)", 32, True),
        _dex("blueberry", "Blueberry Pokédex (The Indigo Disk)", 33, True),
    )

def build_pokemon_modules(api):
    modules = []
    for game_id, name, pokedex_ids, color in APPROVED_POKEMON_GAMES:
        module = PokemonModule(game_id=game_id, display_name=name, pokedex_ids=pokedex_ids, color=color)
        module.attach_api(api)
        module.pokedexes = GAME_POKEDEXES[game_id]
        module.trading_enabled = game_id in TRADING_ENABLED_GAME_IDS
        modules.append(module)

    # Preserve legacy database references without offering the old generic game.
    legacy = PokemonModule(game_id="pokemon", display_name="Pokémon (legacy listings)", pokedex_ids=(1,), color=0x5865F2)
    legacy.attach_api(api)
    legacy.pokedexes = (_dex("main", "Legacy Pokédex", 1),)
    legacy.selectable = False
    modules.append(legacy)
    return modules
