"""Project invite links and member management."""

import uuid

from test_crowdcode_suite import _auth, _login, client  # noqa: F401  (fixture re-export)

API = "/api/v1"


def _register(c, name):
    r = c.post(
        f"{API}/auth/register",
        json={"email": f"{name}@example.com", "username": name, "full_name": name.title(), "password": "secret-pass-1"},
    )
    assert r.status_code == 201, r.text
    return r.json()["access_token"]


def _project(c, tok, name):
    org = c.get(f"{API}/organizations", headers=_auth(tok)).json()[0]["id"]
    r = c.post(f"{API}/projects", headers=_auth(tok), json={"organization_id": org, "name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_invite_link_flow(client):  # noqa: F811
    owner = _register(client, f"own{uuid.uuid4().hex[:6]}")
    pid = _project(client, owner, "Invite Test")
    other_pid = _project(client, owner, "Private Sibling")

    inv = client.post(f"{API}/projects/{pid}/invites", headers=_auth(owner),
                      json={"roles": ["observer"], "expires_in_days": 7, "max_uses": 1}).json()
    token = inv["token"]
    assert inv["state"] == "active"
    # The list never contains the secret.
    listed = client.get(f"{API}/projects/{pid}/invites", headers=_auth(owner)).json()
    assert listed and "token" not in listed[0]

    # Public preview, no auth.
    pv = client.get(f"{API}/invites/{token}").json()
    assert pv["state"] == "active" and pv["project"]["name"] == "Invite Test" and pv["roles"] == ["observer"]
    assert client.get(f"{API}/invites/not-a-real-token").status_code == 404

    guest_name = f"gst{uuid.uuid4().hex[:6]}"
    guest = _register(client, guest_name)
    r = client.post(f"{API}/invites/{token}/accept", headers=_auth(guest)).json()
    assert r["status"] == "joined" and r["roles"] == ["observer"]
    # Accepting again is harmless and does not use the link up further.
    assert client.post(f"{API}/invites/{token}/accept", headers=_auth(guest)).json()["status"] == "already_member"
    # Joining one project must not open the owner's other projects.
    assert client.get(f"{API}/projects/{other_pid}", headers=_auth(guest)).status_code == 403
    assert other_pid not in [p["id"] for p in client.get(f"{API}/projects", headers=_auth(guest)).json()]

    # max_uses=1 -> used up for a third person.
    third = _register(client, f"thr{uuid.uuid4().hex[:6]}")
    assert client.get(f"{API}/invites/{token}").json()["state"] == "used_up"
    assert client.post(f"{API}/invites/{token}/accept", headers=_auth(third)).status_code == 410

    # Revoke.
    inv2 = client.post(f"{API}/projects/{pid}/invites", headers=_auth(owner),
                       json={"roles": ["developer"], "expires_in_days": None}).json()
    assert inv2["expires_at"] is None
    client.delete(f"{API}/projects/{pid}/invites/{inv2['id']}", headers=_auth(owner))
    assert client.post(f"{API}/invites/{inv2['token']}/accept", headers=_auth(third)).status_code == 410

    # Non-admins cannot make links.
    assert client.post(f"{API}/projects/{pid}/invites", headers=_auth(guest), json={}).status_code == 403


def test_member_roles_and_last_admin(client):  # noqa: F811
    owner_name = f"own{uuid.uuid4().hex[:6]}"
    owner = _register(client, owner_name)
    pid = _project(client, owner, "Roles Test")
    inv = client.post(f"{API}/projects/{pid}/invites", headers=_auth(owner), json={"roles": ["developer"]}).json()
    dev = _register(client, f"dev{uuid.uuid4().hex[:6]}")
    client.post(f"{API}/invites/{inv['token']}/accept", headers=_auth(dev))

    members = client.get(f"{API}/projects/{pid}", headers=_auth(owner)).json()["members"]
    owner_id = next(m["id"] for m in members if m["username"] == owner_name)
    dev_id = next(m["id"] for m in members if m["id"] != owner_id)

    # The only admin cannot drop their admin role or be removed.
    r = client.put(f"{API}/projects/{pid}/members/{owner_id}", headers=_auth(owner), json={"roles": ["developer"]})
    assert r.status_code == 409
    assert client.delete(f"{API}/projects/{pid}/members/{owner_id}", headers=_auth(owner)).status_code == 409
    assert client.put(f"{API}/projects/{pid}/members/{dev_id}", headers=_auth(owner), json={"roles": ["bogus"]}).status_code == 400

    # Promote the developer, then the owner may step down.
    r = client.put(f"{API}/projects/{pid}/members/{dev_id}", headers=_auth(owner),
                   json={"roles": ["developer", "project_admin"]}).json()
    assert r["roles"] == ["project_admin", "developer"]
    assert client.put(f"{API}/projects/{pid}/members/{owner_id}", headers=_auth(owner),
                      json={"roles": ["developer"]}).status_code == 200

    # Removing someone cuts their access.
    assert client.delete(f"{API}/projects/{pid}/members/{owner_id}", headers=_auth(dev)).status_code == 200
    # The owner still owns the workspace, so they keep access through that.
    assert client.get(f"{API}/projects/{pid}", headers=_auth(owner)).status_code == 200


def test_assign_unknown_user_message(client):  # noqa: F811
    owner = _register(client, f"own{uuid.uuid4().hex[:6]}")
    pid = _project(client, owner, "Unknown Test")
    r = client.post(f"{API}/projects/{pid}/members", headers=_auth(owner),
                    json={"email_or_username": "nobody-here", "roles": ["developer"]})
    assert r.status_code == 404 and "invite link" in r.json()["detail"]
