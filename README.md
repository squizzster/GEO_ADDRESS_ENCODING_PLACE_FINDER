# Geo address and place finder

A standalone Python script for finding streets, numbered addresses, landmarks and businesses with Google Places and HERE. It returns an ordered JSON array, combines likely duplicates and includes separate pickup and letter delivery hints for each result.

**[Download the standalone Python file](https://raw.githubusercontent.com/squizzster/GEO_ADDRESS_ENCODING_PLACE_FINDER/main/find_a_place.pyz)** · Python 3.9 or newer · Standard library only

## Try it offline

Save `find_a_place.pyz` and run it with Python. This one file contains the whole program and a synthetic example. The demo needs no keys or network access.

```sh
python3 find_a_place.pyz --demo
python3 find_a_place.pyz --demo --explain
```

The demo combines two reports of the same address. One provides a road and postcode district. The other supplies a house number and full postcode. The first result includes these fields.

```json
{
  "_short_address": "27 Perran Road, Example Park, MK6 1AA",
  "DELIVERY_IS_POSSIBLE": true,
  "_pick_up_accuracy": "SPECIFIC",
  "post_code": "MK6 1AA",
  "_post_code": {"score": 3, "part_1": "MK", "part_2": "6", "part_3": "1AA"},
  "_source": ["google_maps", "here_maps"],
  "_count": 2
}
```

## Configure live searches

Supply your own credentials for one or both providers. Use environment variables or a private `.env` file next to the executable. The file accepts one `NAME=value` assignment per line. Environment variables take precedence. The program reads these settings locally and sends each provider its own query and credentials.

| Variable | Purpose |
| --- | --- |
| `ADDRESS_SYS_HERE_MAPS_API_KEY` | HERE Discover key |
| `ADDRESS_SYS_PLACES_API_KEY` | Google Places Text Search (New) key |
| `ADDRESS_SYS_GOOGLE_REFERER` | Optional HTTP Referer for the Google key. Use the full permitted URL if required. |
| `ADDRESS_SYS_GOOGLE_REFERER_BASE` | Only needed when the Referer setting contains a path. The script prepends this base URL to that path. A full Referer URL takes priority. |
| `ADDRESS_SYS_BIAS_LAT` | Optional search centre latitude in decimal degrees, from −90 to 90 |
| `ADDRESS_SYS_BIAS_LNG` | Optional search centre longitude in decimal degrees, from −180 to 180 |

When deploying to another server, configure the settings there too. The standalone file contains no server settings. If `ADDRESS_SYS_GOOGLE_REFERER` is a relative path, use the permitted base URL in `ADDRESS_SYS_GOOGLE_REFERER_BASE`. Without a base URL the script stops the Google request locally. An HTTP 403 means the request reached a server and was denied. The status alone does not identify the restriction.

Keep credentials, private queries and saved provider replies out of Git. This repository ignores `.env` and `replays/`. The included examples and tests use invented data and dummy credentials. The standalone build reads only the packaged Python files and the synthetic demo.

Live requests can incur provider charges. Check the planned calls and Google field mask with `--dry-run` before searching. The preview omits credentials. Each live search sends new requests.

```sh
python3 find_a_place.pyz "peace pagoda" --dry-run
python3 find_a_place.pyz "peace pagoda"
python3 find_a_place.pyz "Japanese restaurant" --explain
python3 find_a_place.pyz "train station" --bias 52.042071 -0.758202 --limit 3
python3 find_a_place.pyz "Perran Avenue" --provider here
python3 find_a_place.pyz --help
```

Omitting the query runs the example text `27 perran ` as a **live search** unless you select an offline option. The default limit is two results per provider. A negative limit is rejected before any provider call. Use `--google-region GB` to override the default Google region hint (`uk`). The optional `--google-metadata` requests the provider's formatted address and plus code in addition to the five standard fields.

### Set the search centre

Export both environment variables to change the default for live searches, batches and previews. For example, preview a search centred on London without calling either provider.

```sh
export ADDRESS_SYS_BIAS_LAT=51.5
export ADDRESS_SYS_BIAS_LNG=-0.125
python3 find_a_place.pyz "station" --dry-run
```

An explicit `--bias LAT LON` or Python `bias={"lat": 51.5, "lon": -0.125}` takes priority. With neither variable set, the default is Milton Keynes, UK. An incomplete or invalid pair gives an error before any network call. Both providers and `km_from_bias` use the same centre. The geographical bias favours nearby places but allows distant results. Offline demos and replays keep their recorded centre.

## How to interpret results

A single lookup uppercases the text and preserves any whitespace in a quoted query. Google requires at least two characters. `--provider auto` uses the available keys. You can explicitly select `google`, `here` or `both`.

1. Google and HERE run concurrently. Google candidates are processed first, preserving each provider's order.
2. Each candidate gets a consistent address format, a postcode precision score and a straight-line distance from the search centre.
3. A repeated ID counts as another occurrence. Other candidates join the first matching group or start a new one. The first result in a group retains its ID and coordinates.
4. The output keeps the order in which groups appeared. There is no final sort by distance or count.

| Field | Meaning |
| --- | --- |
| `_address`, `_short_address`, `_address_no_title` | Three display formats for the selected address |
| `DELIVERY_IS_POSSIBLE` | Boolean hint that the address could get a letter to the intended property, unit or business. |
| `_pick_up_accuracy` | Pickup hint for this result. Always `ACCURATE`, `SPECIFIC` or `GENERAL`. |
| `post_code`, `_post_code` | Supplied postcode and its parsed components. An absent postcode may be omitted or null. |
| `lat`, `lon`, `km_from_bias` | Coordinates and straight-line distance in kilometres. If either coordinate is missing, the distance field uses the placeholder `1000`. Check the coordinates before using the distance. |
| `_position` | One-based position among usable rows in that provider response |
| `_source`, `_count`, `_other_addr` | Contributing sources, number of occurrences and alternative addresses. One provider can contribute multiple occurrences. |

For a named place, `_short_address` uses the title and postcode. For a street address it uses the house number and road, district or town, and postcode. It keeps the road name as supplied, so `Perran Avenue` stays `Perran Avenue`.

### Letter delivery

Each result has one `DELIVERY_IS_POSSIBLE` boolean. The finder accepts a plausible destination with a full UK postcode. No personal name or precise map pin is required. A block of flats can have an `ACCURATE` pickup location while a letter still needs a flat number.

| What the provider identifies | Example | `DELIVERY_IS_POSSIBLE` |
| --- | --- | --- |
| Town, postcode or street alone | Milton Keynes, `MK6 2DE` or Perran Avenue | `false` |
| Landmark | Milton Keynes Peace Pagoda | `false` |
| Ordinary numbered address | 27 or 21B Perran Avenue, MK6 2DE | `true` |
| Named property | Manor Farm or The Gatehouse, Bullington End, MK19 7BQ | `true` |
| Shared building alone | Luminous House, 300 South Row, MK9 2FR | `false` |
| Named business at an address | Example Solicitors, Luminous House | `true` |
| Flat, office or room within a property | Flat 3, 10 Upper George Street or Office 111, Luminous House | `true` |
| Missing or partial postcode after merging | 399 South Row, MK9 2 | `false` |

Examples assume a full postcode unless marked incomplete. A Google `premise` tag alone is common on ordinary houses. A separate building name alongside a street number is treated as a possible shared building unless a tenant or unit is identified. A standalone house or farm name can identify a destination without a street number.

A flat can have its own street number. A `subpremise` tag alone leaves the address eligible. A bare numeric `subpremise` with no unit gets `false` when HERE also estimates that same numbered address. A lettered number such as `15A` stays intact. If the search explicitly specifies a flat, office or unit, its identifier must survive in the displayed address.

The hint is an estimate. Providers can omit information about shared properties, and the flag cannot verify who receives mail or whether a suggestion is the business you searched for. The check adds no provider calls and leaves matching and ordering unchanged. Use `--explain` to compare `before_merge` with `locations` after postcode completion.

### Pickup hints

Each entry gets its own hint from the returned location. A search for `MK6 2` can return the postcode sector (`GENERAL`) alongside a named shop (`SPECIFIC`). The hint says how clearly the result identifies a pickup point. It does not measure how well the result matches the query or guarantee vehicle access.

| Value | Meaning | Examples |
| --- | --- | --- |
| `ACCURATE` | A mapped property or designated pickup point with coordinates | An individually mapped house, a taxi rank or a rideshare pickup zone |
| `SPECIFIC` | A recognisable destination where the driver may need meeting instructions | Milton Keynes Peace Pagoda, a station, a hospital, a junction or an estimated numbered address |
| `GENERAL` | A broad location or too little evidence to locate a pickup | Oxford Street, a district, `MK6 2`, `MK6 2DE`, an unknown type or an incomplete coordinate pair |

The script uses the existing [Google place types](https://developers.google.com/maps/documentation/places/web-service/place-types), [HERE address results](https://docs.here.com/geocoding-and-search/docs/result-types-address) and [HERE place categories](https://docs.here.com/geocoding-and-search/docs/places-category-system-full). It makes no extra requests. A HERE point address (`PA` or `MPA`) with a house number can qualify as `ACCURATE`. An interpolated address or a Google street address alone is `SPECIFIC`.

For merged results, a HERE point address can confirm a Google street address when the street and number match, the known postcode parts agree and the pins are close. If a merged pin is more than 50 metres from the retained pin, an otherwise `ACCURATE` result becomes `SPECIFIC`. A street that gains a house number during postcode completion keeps its original pin and can only reach `SPECIFIC`. Use `--explain` to compare each provider's hint in `before_merge` with the final entries in `locations`.

### Duplicate detection and postcode completion

A candidate can join an existing group when its non-empty address is a literal prefix of the retained comparison address, the two points are within 49 whole metres, or address similarity exceeds 84.5%. A second text check accepts matching full postcodes with a secondary score of at least 0.750 and separation under 150 metres. Blank addresses cannot establish a text match. See [the matching code](place_search/matching.py) for the exact formulas.

A postcode can improve only when the candidate offers more detail and the unrounded similarity to the displayed address is **at least 90%**. Conflicting known streets, house numbers or postcode components block the update. The four precision levels are missing (0), district such as `MK6` (1), sector such as `MK6 2` (2) and full postcode such as `MK6 2DE` (3). The program never guesses missing postcode characters.

Two businesses in the same building can be grouped by proximity. A landmark can also appear twice if its pins and address descriptions differ. Use `--explain` to inspect `before_merge`, pairwise `decisions` and any `postcode_action`. The results are suggestions. Confirm the exact pickup or delivery point when it matters.

### Response times and failures

Both deadlines start when provider work begins. The program returns as soon as all providers finish.

| Time | When a provider is still pending |
| --- | --- |
| 600 ms | Return the available matches. If there are none, continue waiting. |
| 600–1,000 ms | Return the first usable match as soon as it arrives. |
| 1,000 ms | Stop waiting. Ignore late results. |

Errors, empty responses and malformed rows do not trigger the early cutoff. Transient failures can make up to three attempts within the same time budget. A blocked network operation may finish in the background. Interpreter startup, final merging and output take additional time.

If one provider fails, the other provider's valid results are still returned. Each candidate needs a non-blank ID and either a usable address or a complete coordinate pair. Out-of-range or non-finite coordinates and malformed address fields cause that row to be skipped. Use `--explain` to check which requests returned, which rows survived and why a postcode was updated or kept.

The CLI writes JSON to standard output and warnings to standard error. A successful response with no usable matches produces `[]`. If all requests fail or an input file cannot be processed, the command reports the error and exits with status 1. Invalid command syntax exits with status 2.

## Use the Python source

Clone this repository to run the source directly, import it, run the offline tests or rebuild the standalone executable.

```sh
git clone https://github.com/squizzster/GEO_ADDRESS_ENCODING_PLACE_FINDER.git
cd GEO_ADDRESS_ENCODING_PLACE_FINDER
python3 find_a_place.py --demo
python3 -m unittest discover -v
python3 build_standalone.py
```

```python
from place_search import replay, search

example = replay("trace/place-search-example.json", explain=True)
print(example["decisions"][-1])

# Preview a lookup without opening a network connection.
plan = search("Milton Keynes Central", dry_run=True)
print(plan["planned_calls"])
```

The Python `search()` function reads environment variables or an explicitly supplied credentials dictionary. The command-line entry point also loads a neighbouring `.env` file. To load that file from Python, import `settings` from `place_search.providers` and pass `credentials=settings(Path(".env"))` using `pathlib.Path`.

A normal Python call returns a dictionary with `locations` and `warnings`. Use `place_search.SearchError` to handle missing provider settings or failure of every request. Invalid inputs can raise `ValueError` or `TypeError`, and file operations can raise `OSError`.

### Batch and replay

`--batch queries.json` accepts a JSON object such as `{"PERRAN": {"text": "Perran Avenue"}}`. It can add a second query ending in `, MK` for each input, with a limit of two results per provider. This suffix stays the same even if you change the search centre. Use `--dry-run` to count calls. Each query text has its own early-return decision. The batch shares a one-second deadline and up to eight workers, so large batches may leave requests unstarted.

`--replay trace/place-search-example.json` uses the [example fixture](trace/place-search-example.json) offline. Replay reads only `input` and `responses_by_request_index`. The latter maps zero-based request indices to provider response bodies. With both providers enabled, request `0` is HERE (`items`) and request `1` is Google (`places`). Use the exact request indices and omit failed requests without renumbering the rest. Keep authenticated URLs and request headers out of replay files.
