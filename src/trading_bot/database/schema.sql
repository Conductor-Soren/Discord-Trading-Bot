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
