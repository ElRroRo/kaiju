"""Shared key handling for the api.data.gov sources (GovInfo, Congress.gov).

Both services use an api.data.gov key (free signup). Kaiju looks for it in
`kaiju.local.json` under `keys`, most specific name first:

    "keys": {"govinfo": "...", "congress": "...", "api_data_gov": "..."}

One api.data.gov key serves both services, so `api_data_gov` alone is enough.
DEMO_KEY is never used in code. With no key, a source SKIPS with the reason
(`MissingKey`), which the capture and backfill runners turn into a status of
"skipped", never an error and never an empty success.

The key is sent in the `X-Api-Key` header (api.data.gov accepts it there), not in
the URL, so it does not end up in logs or in a stored link.

Pure ASCII by project convention.
"""

from .. import settings

SIGNUP = {"govinfo": "https://www.govinfo.gov/api-signup", "congress": "https://api.congress.gov/sign-up/",
          "regulations": "https://open.gsa.gov/api/regulationsgov/ (free api.data.gov key)",
          "uspto": "https://data.uspto.gov/apis/getting-started (free ODP API key)",
          "courtlistener": "https://www.courtlistener.com/help/api/rest/ (free account, API token)"}


class MissingKey(Exception):
    """No api.data.gov key is configured. A skip with instructions, not a failure."""


def key_for(service):
    ks = settings.keys()
    for name in (service, "api_data_gov"):
        v = ks.get(name)
        if v and str(v).strip() and str(v).strip().upper() != "DEMO_KEY":
            return str(v).strip()
    raise MissingKey("no api.data.gov key for %s: add keys.%s (or keys.api_data_gov) to kaiju.local.json; "
                     "free signup at %s" % (service, service, SIGNUP.get(service, "https://api.data.gov/signup/")))


def strict_key_for(service):
    """A key that is NOT an api.data.gov key (USPTO ODP, CourtListener): only `keys.<service>` counts, because
    the shared api.data.gov key does not open those services. Same skip behaviour as `key_for`."""
    v = settings.keys().get(service)
    if v and str(v).strip() and str(v).strip().upper() != "DEMO_KEY":
        return str(v).strip()
    raise MissingKey("no key for %s: add keys.%s to kaiju.local.json; free signup at %s"
                     % (service, service, SIGNUP.get(service, "its developer page")))


def get_json(service, url):
    from .. import net
    payload, _meta = net.get_json(url, headers={"X-Api-Key": key_for(service)})
    return payload
