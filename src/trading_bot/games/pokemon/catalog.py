"""Manually approved Pokémon game/version catalog.

Only add a title after its PokéAPI Pokédex resource has been checked and the
mapping reviewed. Paired releases remain separate selectable game IDs even
when PokéAPI associates them with the same regional Pokédex.
"""
from .module import PokemonModule

# ID, display name, PokéAPI Pokédex IDs, Discord embed color.
# Shared regional Pokédex IDs are intentional for paired releases; the listing
# game_id remains distinct. Version-exclusive availability requires a separate
# reviewed compatibility dataset and is not inferred from the regional Pokédex.
APPROVED_POKEMON_GAMES = [
    ("pokemon-scarlet", "Pokémon Scarlet", (31,), 0xD83A45),
    ("pokemon-violet", "Pokémon Violet", (31,), 0x7546B8),
    ("pokemon-sword", "Pokémon Sword", (27,), 0x38A8D8),
    ("pokemon-shield", "Pokémon Shield", (27,), 0xD94A72),
    ("pokemon-lets-go-pikachu", "Let's Go, Pikachu!", (26,), 0xF5C542),
    ("pokemon-lets-go-eevee", "Let's Go, Eevee!", (26,), 0xA8794A),
    ("pokemon-legends-arceus", "Legends: Arceus", (30,), 0x6B8E9B),
    ("pokemon-legends-za", "Legends: Z-A", ("lumiose-city",), 0x39A96B),
]


def build_pokemon_modules(api):
    modules = []
    for game_id, name, pokedex_ids, color in APPROVED_POKEMON_GAMES:
        module = PokemonModule(game_id=game_id, display_name=name, pokedex_ids=pokedex_ids, color=color)
        module.attach_api(api)
        modules.append(module)
    # Preserve the original generic Pokémon module for existing database rows,
    # but never offer it as a selectable game for new listings.
    legacy = PokemonModule(game_id="pokemon", display_name="Pokémon (legacy listings)", pokedex_ids=(1,), color=0x5865F2)
    legacy.attach_api(api)
    legacy.selectable = False
    modules.append(legacy)
    return modules
