CREATE TABLE index_prices (
    ticker text NOT NULL CHECK (ticker IN ('btc_usd', 'eth_usd')),
    price numeric NOT NULL CHECK (price > 0 AND price < 'Infinity'::numeric),
    timestamp bigint NOT NULL CHECK (timestamp >= 0),
    PRIMARY KEY (ticker, timestamp)
);

CREATE UNIQUE INDEX index_prices_ticker_minute_idx
    ON index_prices (ticker, (timestamp / 60));
