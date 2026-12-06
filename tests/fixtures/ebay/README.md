# eBay Browse API fixtures

Each file is `{"status", "headers", "body"}`, plus `"request"` where it was a search: what was sent. A hand-written
file also has `"_note"`. `tests/test_prices.py` serves them in place of eBay; no test reaches the network.

## Recorded on 2026-12-05 from the production API

One application token request and four searches, made once with a production keyset:

- `token-success.json`: `POST https://api.ebay.com/identity/v1/oauth2/token`, client credentials, scope
  `https://api.ebay.com/oauth/api_scope`.
- `search-sfah-gtin.json`: `GET https://api.ebay.com/buy/browse/v1/item_summary/search` with
  `gtin=9781476753836` (*Salt, Fat, Acid, Heat*, Samin Nosrat), `sort=price`, `limit=100` and
  `filter=buyingOptions:{FIXED_PRICE},itemLocationCountry:US`, headers `X-EBAY-C-MARKETPLACE-ID: EBAY_US` and
  `X-EBAY-C-ENDUSERCTX: contextualLocation=country%3DUS%2Czip%3D<ZIP>`. Four listings.
- `search-sfah-title.json`: the same, with `q=Salt, Fat, Acid, Heat Nosrat` and `category_ids=267` in place of the
  `gtin`. Forty-two listings, among them postcards, art prints, a notebook set and a magazine, which the filter
  must drop, and copies listed as "Heat Salt, Fat, Acid", which it does not recognise.
- `search-food-lab-title.json`: `q=The Food Lab Lopez-Alt`, `category_ids=267`. Thirty-seven listings, nearly all
  real copies, most with the subtitle run into the title.
- `search-no-results.json`: the same search for words no listing has.

What the recording showed (design §9, "Stop and report"): the `gtin` search finds the edition; every listing has a
shipping cost; cookbooks come back under category 267, in its leaf 261186 (a few in 1105, 280, 29223 and 171223,
all under 267); and nearly every real copy names the author.

Scrubbed before saving: the access token (`REDACTED-TOKEN`), every `seller` object (username and feedback), and the
fields eBay works out from the buyer's ZIP (`distanceFromPickupLocation`, the estimated delivery dates in
`shippingOptions`). The ZIP sent is shown as 10001. Only these listing fields were kept: `itemId`, `title`,
`leafCategoryIds`, `categories`, `price`, `itemGroupType`, `condition`, `conditionId`, `shippingOptions`
(`shippingCostType`, `shippingCost`), `buyingOptions`, `itemWebUrl`, `itemLocation` (`postalCode`, already cut to
three digits by eBay, and `country`), `legacyItemId`, `epid`, `listingMarketplaceId` and `itemCreationDate`. Images,
`itemHref` and the paging links were dropped.

## Hand-written

- `token-failure.json`, `search-bad-token.json`: copied from Matinee's recorded answers (the same API, recorded
  2026-12-03): a token request with credentials that do not exist, and a search with a made-up token.
- `error-429.json`, `error-500.json`: in the shape of `search-bad-token.json` (an `errors` array of `errorId`,
  `domain`, `category`, `message`). eBay was not asked to produce them.
- `search-sfah-edge-cases.json`: a listing copied from `search-sfah-title.json` and changed, once per case the
  recorded searches did not contain: no shipping cost, no shipping options, another currency, for parts, a link
  that is not eBay's, a variation listing, and no postal code (the only usable one).
