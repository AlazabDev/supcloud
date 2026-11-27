#!/usr/bin/env python3
"""Production HTTP/UI smoke check. Does not modify SupCloud data."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import app

expected = {"connections", "add_connection", "connection_detail", "project_resources", "api_fleet", "dashboard"}
registered = {rule.endpoint for rule in app.url_map.iter_rules()}
missing = expected - registered
if missing:
    raise SystemExit(f"Missing endpoints: {sorted(missing)}")

with app.test_client() as client:
    response = client.get('/login')
    assert response.status_code == 200, f'/login returned {response.status_code}'
    assert b'<html' in response.data.lower(), '/login is not an HTML page'
    response = client.get('/connections')
    assert response.status_code in (302, 303), f'/connections returned {response.status_code}'
    response = client.get('/this-route-is-not-present')
    assert response.status_code == 404, f'custom 404 returned {response.status_code}'
    response = client.get('/api/session/properties')
    assert response.status_code == 404, f'unsupported API returned {response.status_code}'
print('SMOKE PASS: endpoints, login, protected redirects, 404 page, unknown API')
