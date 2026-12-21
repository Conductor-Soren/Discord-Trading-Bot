CREATE TABLE IF NOT EXISTS users (
    discord_user_id INTEGER PRIMARY KEY,
    username TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS games (
    game_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    trade_channel_id INTEGER,
    giveaway_channel_id INTEGER,
    request_channel_id INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS listings (
    id TEXT PRIMARY KEY,
    game_id TEXT NOT NULL,
    owner_id INTEGER NOT NULL,
    listing_type TEXT NOT NULL CHECK (
        listing_type IN ('trade', 'giveaway', 'open_offer', 'request')
    ),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (
        status IN ('draft', 'open', 'pending', 'completed', 'closed', 'expired')
    ),
    title TEXT,
    description TEXT,
    dex_id TEXT,
    discord_channel_id INTEGER,
    discord_message_id INTEGER,
    discord_thread_id INTEGER,
    expires_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (game_id) REFERENCES games(game_id),
    FOREIGN KEY (owner_id) REFERENCES users(discord_user_id)
);

CREATE TABLE IF NOT EXISTS listing_items (
    id TEXT PRIMARY KEY,
    listing_id TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('offering', 'requesting')),
    item_data TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (listing_id) REFERENCES listings(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS offers (
    id TEXT PRIMARY KEY,
    listing_id TEXT NOT NULL,
    offeror_id INTEGER NOT NULL,
    target_id INTEGER,
    parent_offer_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'accepted', 'declined', 'withdrawn', 'countered', 'cancelled')
    ),
    message TEXT,
    trade_mode TEXT NOT NULL DEFAULT 'keep' CHECK (trade_mode IN ('keep', 'touch')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (listing_id) REFERENCES listings(id),
    FOREIGN KEY (offeror_id) REFERENCES users(discord_user_id)
);

CREATE TABLE IF NOT EXISTS offer_items (
    id TEXT PRIMARY KEY,
    offer_id TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('offering', 'requesting')),
    item_data TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (offer_id) REFERENCES offers(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS trades (
    id TEXT PRIMARY KEY,
    listing_id TEXT NOT NULL,
    accepted_offer_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'arranging' CHECK (
        status IN ('arranging', 'completed', 'cancelled', 'disputed')
    ),
    discord_thread_id INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT,
    FOREIGN KEY (listing_id) REFERENCES listings(id),
    FOREIGN KEY (accepted_offer_id) REFERENCES offers(id)
);

CREATE TABLE IF NOT EXISTS trade_confirmations (
    trade_id TEXT NOT NULL,
    discord_user_id INTEGER NOT NULL,
    confirmed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (trade_id, discord_user_id),
    FOREIGN KEY (trade_id) REFERENCES trades(id) ON DELETE CASCADE,
    FOREIGN KEY (discord_user_id) REFERENCES users(discord_user_id)
);

CREATE TABLE IF NOT EXISTS trade_feedback (
    id TEXT PRIMARY KEY,
    trade_id TEXT NOT NULL,
    from_user_id INTEGER NOT NULL,
    to_user_id INTEGER NOT NULL,
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (trade_id, from_user_id),
    FOREIGN KEY (trade_id) REFERENCES trades(id),
    FOREIGN KEY (from_user_id) REFERENCES users(discord_user_id),
    FOREIGN KEY (to_user_id) REFERENCES users(discord_user_id)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id INTEGER,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    details TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_listings_game_status
    ON listings(game_id, status);
CREATE INDEX IF NOT EXISTS idx_listings_owner
    ON listings(owner_id);
CREATE INDEX IF NOT EXISTS idx_offers_listing_status
    ON offers(listing_id, status);
CREATE INDEX IF NOT EXISTS idx_trades_status
    ON trades(status);


CREATE TABLE IF NOT EXISTS pokemon_api_cache (
    cache_key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);


-- Random-draw giveaway state and auditable entry/draw history.
CREATE TABLE IF NOT EXISTS giveaways (
    listing_id TEXT PRIMARY KEY,
    entries_close_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'accepting' CHECK (status IN ('accepting','awaiting_claim','claimed','closed')),
    current_winner_id INTEGER,
    winner_deadline TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (listing_id) REFERENCES listings(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS giveaway_entries (
    listing_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    entered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    excluded INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (listing_id, user_id),
    FOREIGN KEY (listing_id) REFERENCES listings(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(discord_user_id)
);
CREATE TABLE IF NOT EXISTS giveaway_draws (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id TEXT NOT NULL,
    winner_id INTEGER NOT NULL,
    draw_number INTEGER NOT NULL,
    drawn_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    outcome TEXT NOT NULL DEFAULT 'pending' CHECK (outcome IN ('pending','claimed','no_response','redrawn')),
    FOREIGN KEY (listing_id) REFERENCES listings(id) ON DELETE CASCADE,
    FOREIGN KEY (winner_id) REFERENCES users(discord_user_id)
);

-- User profile presentation and self-managed Pokémon collection progress.
CREATE TABLE IF NOT EXISTS user_profiles (
    user_id INTEGER PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    favorite_pokemon TEXT,
    favorite_game TEXT,
    favorite_type TEXT,
    public_profile INTEGER NOT NULL DEFAULT 1,
    wishlist_notifications INTEGER NOT NULL DEFAULT 1,
    wishlist_public INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(discord_user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS pokemon_collection_entries (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    game_id TEXT NOT NULL,
    pokemon_name TEXT NOT NULL,
    national_dex_number INTEGER NOT NULL,
    game_dex_number INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('registered', 'owned')),
    shiny INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, game_id, national_dex_number, status),
    FOREIGN KEY (user_id) REFERENCES users(discord_user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_collection_user_game
    ON pokemon_collection_entries(user_id, game_id);


-- PokéExchange persistent leaderboard message configuration.
CREATE TABLE IF NOT EXISTS leaderboard_settings (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    dex_message_id INTEGER,
    trades_message_id INTEGER,
    rating_message_id INTEGER,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- Giveaway feedback is deliberately separate from trade reputation and leaderboards.
CREATE TABLE IF NOT EXISTS giveaway_feedback (
    id TEXT PRIMARY KEY,
    listing_id TEXT NOT NULL,
    from_user_id INTEGER NOT NULL,
    to_user_id INTEGER NOT NULL,
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (listing_id, from_user_id),
    FOREIGN KEY (listing_id) REFERENCES listings(id) ON DELETE CASCADE,
    FOREIGN KEY (from_user_id) REFERENCES users(discord_user_id),
    FOREIGN KEY (to_user_id) REFERENCES users(discord_user_id)
);


-- User-managed Pokémon wishlist and one-time listing match notifications.
CREATE TABLE IF NOT EXISTS user_wishlist (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    game_id TEXT NOT NULL DEFAULT '*',
    species_slug TEXT NOT NULL,
    pokemon_name TEXT NOT NULL,
    form TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(user_id, game_id, species_slug, form),
    FOREIGN KEY (user_id) REFERENCES users(discord_user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_user_wishlist_match
    ON user_wishlist(game_id, species_slug);

CREATE TABLE IF NOT EXISTS wishlist_notifications (
    listing_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (listing_id, user_id),
    FOREIGN KEY (listing_id) REFERENCES listings(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(discord_user_id) ON DELETE CASCADE
);
