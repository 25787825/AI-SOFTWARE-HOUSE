# Facebook Connect Agent (DRY-RUN only)

## Scope

This isolated module creates Facebook Page post drafts for review. It does not connect to Facebook, call Meta APIs, publish posts, schedule live posts, or read/write credentials. It uses only the Python standard library and does not change existing agents or scheduled workflows.

## Safety defaults

- `dry_run=True` is mandatory.
- `publishing_enabled=False` is mandatory.
- Owner approval and Page-admin confirmation remain mandatory.
- `publish()` always raises `FacebookPublishBlocked`.
- No access-token, app-secret, page-token, or credential configuration fields exist.
- No network requests are made.

## Local test

```bash
python -m unittest tests.test_facebook_connect_agent -v
```

## Example (local draft only)

```python
from facebook_connect import FacebookConnectAgent

agent = FacebookConnectAgent()
result = agent.run([
    {
        "campaign": "Desi Hood Cars awareness",
        "message": "Discover vehicle listings and dealer updates on Desi Hood Cars.",
    }
])
print(result)
```

The result is a local DRY_RUN plan. It is not sent to Facebook.

## Future live integration

A live integration is intentionally out of scope. It requires a separate reviewed implementation, Meta app review/permissions, secure secret storage, explicit owner approval, Page-admin confirmation, and dedicated tests. Do not add real credentials to this branch or its test fixtures.
