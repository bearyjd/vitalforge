# Claude connector runbook

Sets up the optional read-only connector so Claude can read one person's VitalForge trends.
Do the steps in order. Keep real values out of git: this file uses placeholders only.

| Placeholder | Meaning |
|---|---|
| `<CONNECTOR_HOST>` | Public hostname used by the connector only |
| `<MY_EMAIL>` | The one email allowed in |
| `<TEAM_NAME>` | Cloudflare Zero Trust team name |
| `<ACCESS_AUD>` | Audience tag of the Access application |
| `<PROFILE_SLUG>` | The VitalForge profile Claude may read |
| `<TUNNEL_ID>` | Id of the connector's own tunnel |

Commands assume the production compose file. When building from source, leave out
`-f docker-compose.prod.yml` and add `--build` to `up`.

## Before you start

Answer these first. They could not be checked from the repository.

- Which VitalForge version is running, and on which machine? It must be a build that contains
  `vitalforge_connector/`; the `vitalforge-connector` image exists only after that is merged.
- Is your domain on Cloudflare, and does your Zero Trust plan offer Managed OAuth for a
  self-hosted application? Cloudflare's documentation pages checked on 2026-12-26 did not state
  the plan or whether the feature is in beta.
- What do your existing tunnels expose? The connector gets a new tunnel. Don't reuse one.
- How many profiles does VitalForge hold? The connector reads exactly one.
- Can you reach the host while away, for example over Tailscale?

## 1. Create the sign-in before the address exists

In Cloudflare Zero Trust:

1. Add a **self-hosted** Access application for all of `<CONNECTOR_HOST>`, with no path.
2. Add one **Allow** policy for the email `<MY_EMAIL>`. Add no Bypass or Service Auth policy.
3. Turn on **Managed OAuth** with these settings:
   - Allowed redirect address: `https://claude.ai/api/mcp/auth_callback`. Compare it with
     [Anthropic's current page](https://claude.com/docs/connectors/building/authentication) first.
   - Clients on localhost and loopback addresses: **off**. (Claude Code signs in through
     localhost, so it can't use this connector.)
   - Access token lifetime: 15 minutes. Grant session duration: 2 weeks.
4. Copy the application's audience tag. That is `<ACCESS_AUD>`.

Then create the tunnel on the VitalForge host. Check that the Access application exists before
the last command, which makes the address public:

If `~/.cloudflared/cert.pem` already exists on this host, your other tunnels use it: skip the
`login` line below and leave the file in place.

```bash
cloudflared tunnel login
cloudflared tunnel create vitalforge-connector
cloudflared tunnel route dns vitalforge-connector <CONNECTOR_HOST>
```

Put the tunnel files in a directory outside the repository. The tunnel container runs as user 65532:

```bash
sudo mkdir -p /etc/vitalforge-connector
sudo cp vitalforge_connector/cloudflared.example.yml /etc/vitalforge-connector/cloudflared.yml
sudo cp ~/.cloudflared/<TUNNEL_ID>.json /etc/vitalforge-connector/tunnel-credentials.json
sudo chown 65532 /etc/vitalforge-connector/cloudflared.yml /etc/vitalforge-connector/tunnel-credentials.json
sudo chmod 400 /etc/vitalforge-connector/tunnel-credentials.json
```

Fill in the angle brackets in `/etc/vitalforge-connector/cloudflared.yml`.

Then remove the copies `cloudflared` left in your home directory:

```bash
rm ~/.cloudflared/<TUNNEL_ID>.json
rm ~/.cloudflared/cert.pem   # only if the login above created it
```

`cert.pem` is not limited to this tunnel: whoever reads it can create tunnels and DNS routes in
your zone.

## 2. Start in test mode and connect Claude

Test mode has one tool, `connection_check`. It needs no VitalForge token and reads no health data.

Add to `.env` on the host:

```
CONNECTOR_MODE=test
CONNECTOR_HOST=<CONNECTOR_HOST>
CONNECTOR_ALLOWED_EMAIL=<MY_EMAIL>
CONNECTOR_ACCESS_TEAM=<TEAM_NAME>
CONNECTOR_ACCESS_AUD=<ACCESS_AUD>
CONNECTOR_TUNNEL_CONFIG=/etc/vitalforge-connector/cloudflared.yml
CONNECTOR_TUNNEL_CREDENTIALS=/etc/vitalforge-connector/tunnel-credentials.json
```

```bash
docker compose -f docker-compose.prod.yml --profile connector up -d vitalforge-connector connector-tunnel
docker compose -f docker-compose.prod.yml logs vitalforge-connector
```

The log should say `starting mode=test`. If a setting is missing or malformed, the service stops
and the log names the setting.

In Claude, add a custom connector with the address `https://<CONNECTOR_HOST>/mcp`, sign in with
`<MY_EMAIL>`, and ask Claude to run the connection check.

## 3. If sign-in fails, stop here

Don't add a bypass rule and don't loosen a setting to get past it. Collect:

- the error and reference shown by Claude
- the Access log entry in Cloudflare Zero Trust
- the connector's log. `access refused reason=...` means Cloudflare let the request through and the
  connector refused it. `reason=email` can mean Cloudflare left the email out of the sign-in token.

Then stop the connector (step 7, first command). The fallback is OAuth inside this connector, as a
separate, reviewed change.

## 4. Give it a view-only account and go live

1. In VitalForge's admin pages, create an account for the connector with the role **user**, not
   admin. An admin's token can read every profile, and the connector refuses to run with one.
2. Give that account **view** on `<PROFILE_SLUG>` and nothing else.
3. Sign in as that account in a private window, open `/auth/account`, and create a token.
4. Save it in a file only the connector's user (10001) can read. Type the token at the prompt, so
   it stays out of your shell history:

   ```bash
   sudo sh -c 'umask 077; stty -echo; head -n 1 > /etc/vitalforge-connector/vitalforge-token; stty echo'
   sudo chown 10001 /etc/vitalforge-connector/vitalforge-token
   sudo chmod 400 /etc/vitalforge-connector/vitalforge-token
   ```

5. Change `.env`, then run the `up` command from step 2 again:

   ```
   CONNECTOR_MODE=live
   CONNECTOR_PROFILE_SLUG=<PROFILE_SLUG>
   CONNECTOR_TOKEN_FILE=/etc/vitalforge-connector/vitalforge-token
   ```

6. If Claude still shows only the connection check, disconnect and reconnect the connector.
7. Ask Claude for last week's numbers and compare them with your dashboard.

Limits are 20 calls a minute and 300 a day, counted since the last restart.

## 5. Check it from outside

From a device with Tailscale off:

- `https://<CONNECTOR_HOST>/mcp` without a sign-in is refused, and so is another email address.
- `https://<CONNECTOR_HOST>/`, `/health` and `/p/<PROFILE_SLUG>/` show no VitalForge page, even
  after signing in.
- The dashboard and weight addresses don't open.

## 6. Practice cutting off access

1. In Cloudflare, revoke the Access application's existing tokens. Note the time.
2. Keep asking Claude for `data_status` and note when it stops working. Cloudflare's documentation
   doesn't say whether this also cancels Managed OAuth's longer-lived refresh tokens, so this test is
   how you find out. Wait at least 20 minutes, longer than one access token lasts.
3. Stop the tunnel. **This is the dependable cutoff**, whatever step 2 showed:

   ```bash
   docker compose -f docker-compose.prod.yml --profile connector stop connector-tunnel
   ```

4. Check that Claude can't read anything, then start the tunnel again if you want to keep it.

## 7. Remove it completely

1. Stop and remove both containers:

   ```bash
   docker compose -f docker-compose.prod.yml --profile connector rm -sf connector-tunnel vitalforge-connector
   ```

2. Remove the connector in Claude. Readings already in chats stay there until you delete those chats.
3. In VitalForge, revoke the token and delete the connector's account.
4. In Cloudflare, delete the DNS name, then the tunnel, then the Access application, in that order,
   so the address is never public without its sign-in.
5. Delete `/etc/vitalforge-connector` and the `CONNECTOR_` lines in `.env`.
6. Check that `~/.cloudflared` holds no `<TUNNEL_ID>.json`, and no `cert.pem` that you created for
   this connector.

The connector makes no database changes, so there is nothing to roll back there.

## Optional, once it works

Add a Cloudflare rule that allows `/mcp` only from Anthropic's published connector ranges. On
2026-12-26 these were `160.79.104.0/21` and `153.61.216.0/21`; check
[the current list](https://platform.claude.com/docs/en/api/ip-addresses). This is an extra layer,
never the only one: every Anthropic customer shares those ranges.
