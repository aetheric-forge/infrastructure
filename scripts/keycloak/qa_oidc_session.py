"""Interactive QA only. No credential files, token cache or changes to existing clients."""
import getpass
import hashlib
import json
import ssl
import sys
import warnings
from pathlib import Path
from urllib import request, parse, error

ORIGIN = 'https://qa-sso.aethericforge.ca'
REALM = 'int.aethericforge.ca'
ADMIN = ORIGIN + '/admin/realms/' + REALM
ISSUER = ORIGIN + '/realms/' + REALM
PIN = '97f962474e383262b3173c93e9641ac3ca5b92e77776aa255342f72cc20b95e4'
SCOPE, CLIENTS = json.loads(r'''[
  {
    "name": "groups",
    "protocol": "openid-connect",
    "attributes": {
      "include.in.token.scope": "true",
      "display.on.consent.screen": "false"
    },
    "protocolMappers": [
      {
        "name": "groups",
        "protocol": "openid-connect",
        "protocolMapper": "oidc-group-membership-mapper",
        "config": {
          "claim.name": "groups",
          "full.path": "false",
          "access.token.claim": "true",
          "id.token.claim": "true",
          "userinfo.token.claim": "true"
        }
      }
    ]
  },
  [
    {
      "clientId": "argocd",
      "protocol": "openid-connect",
      "enabled": false,
      "publicClient": false,
      "clientAuthenticatorType": "client-secret",
      "standardFlowEnabled": true,
      "implicitFlowEnabled": false,
      "directAccessGrantsEnabled": false,
      "serviceAccountsEnabled": false,
      "fullScopeAllowed": false,
      "redirectUris": [
        "https://qa-argocd.int.aethericforge.ca/auth/callback"
      ],
      "webOrigins": [
        "https://qa-argocd.int.aethericforge.ca"
      ],
      "attributes": {},
      "defaultClientScopes": [
        "basic",
        "profile",
        "email",
        "groups"
      ],
      "optionalClientScopes": [],
      "protocolMappers": []
    },
    {
      "clientId": "seaweedfs-console",
      "protocol": "openid-connect",
      "enabled": false,
      "publicClient": false,
      "clientAuthenticatorType": "client-secret",
      "standardFlowEnabled": true,
      "implicitFlowEnabled": false,
      "directAccessGrantsEnabled": false,
      "serviceAccountsEnabled": false,
      "fullScopeAllowed": false,
      "redirectUris": [
        "https://qa-console.int.aethericforge.ca/oauth2/callback"
      ],
      "webOrigins": [
        "https://qa-console.int.aethericforge.ca"
      ],
      "attributes": {
        "pkce.code.challenge.method": "S256"
      },
      "defaultClientScopes": [
        "basic",
        "profile",
        "email",
        "groups"
      ],
      "optionalClientScopes": [],
      "protocolMappers": [
        {
          "name": "audience",
          "protocol": "openid-connect",
          "protocolMapper": "oidc-audience-mapper",
          "config": {
            "included.client.audience": "seaweedfs-console",
            "access.token.claim": "true",
            "id.token.claim": "false"
          }
        }
      ]
    }
  ]
]''')
GROUPS = {'argocd-admins', 'seaweedfs-admins'}


def check(ok, reason):
    if not ok:
        raise SystemExit(reason)


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def session():
    check(sys.stdin.isatty(), 'Run directly in Terminal on Hermes.')
    warnings.simplefilter('error', getpass.GetPassWarning)
    pem = (Path.home()/'.config/forge-local-v2/qa-root.crt').read_text()
    der = ssl.PEM_cert_to_DER_cert(pem)
    check(hashlib.sha256(der).hexdigest() == PIN, 'Unexpected QA certificate authority')
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cadata=der)
    opener = request.build_opener(request.ProxyHandler({}), NoRedirect(),
                                  request.HTTPSHandler(context=ctx))
    with opener.open(ISSUER + '/.well-known/openid-configuration', timeout=12) as r:
        check(json.load(r)['issuer'] == ISSUER, 'Issuer mismatch')
    secret = getpass.getpass('QA aetheric-provisioner client secret (hidden): ')
    check(secret, 'Empty secret')
    body = parse.urlencode(dict(grant_type='client_credentials', scope='kc-admin-api',
                                client_id='aetheric-provisioner', client_secret=secret)).encode()
    with opener.open(ISSUER + '/protocol/openid-connect/token', body, timeout=15) as r:
        token = json.load(r)['access_token']

    def api(path, data=None, method=None):
        headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
        payload = None if data is None else json.dumps(data).encode()
        req = request.Request(ADMIN + ('/' + path if path else ''), payload, headers, method=method)
        with opener.open(req, timeout=30) as resp:
            content = resp.read()
            return json.loads(content) if content else None
    return api


def one(rows, message):
    check(len(rows) == 1, message)
    return rows[0]


def mapper_ok(actual, expected):
    return any(m.get('protocolMapper') == expected['protocolMapper'] and
               all(m.get('config', {}).get(k) == v for k, v in expected['config'].items())
               for m in actual)


def run(api):
    realm = api('')
    check(realm['realm'] == REALM, 'Wrong realm')
    components = api('components?parent=' + realm['id'])
    ldap = one([x for x in components if x['providerId'] == 'ldap' and x['name'] == 'Erwin'],
               'Expected one Erwin LDAP provider')
    cfg = ldap['config']
    check(cfg.get('editMode') == ['READ_ONLY'] and cfg.get('customUserSearchFilter') == ['(mail=*)']
          and cfg.get('connectionUrl') == ['ldaps://ldap.int.aethericforge.ca:636'],
          'Unexpected LDAP source or eligibility filter')
    mapper = one([x for x in api('components?parent=' + ldap['id'])
                  if x['providerId'] == 'group-ldap-mapper' and x['name'] == 'Erwin POSIX groups'],
                 'Missing or ambiguous group mapper')
    cfg = mapper['config']
    check(cfg.get('mode') == ['READ_ONLY'] and cfg.get('membership.ldap.attribute') == ['memberUid']
          and cfg.get('drop.non.existing.groups.during.sync') == ['false'], 'Unexpected mapper settings')
    path = 'user-storage/' + ldap['id'] + '/mappers/' + mapper['id'] + '/sync?direction=fedToKeycloak'
    result = api(path, method='POST')
    check(result is not None and result.get('failed', 0) == 0, 'Group sync failed')
    print('LDAP to Keycloak group sync complete.')
    users = [u for u in api('users?max=100&briefRepresentation=false')
             if u.get('federationLink') == ldap['id']]
    user = one(users, 'Check eligible LDAP user count before continuing')
    check(user.get('enabled') and user.get('email'), 'Unexpected account state')
    memberships = {g['path'] for g in api('users/' + user['id'] + '/groups?max=100')}
    for name in sorted(GROUPS):
        check('/' + name in memberships, 'Missing effective membership in ' + name)
        print('Verified', name)
    scopes = [x for x in api('client-scopes') if x['name'] == 'groups']
    if not scopes:
        api('client-scopes', SCOPE)
        scopes = [x for x in api('client-scopes') if x['name'] == 'groups']
    sid = one(scopes, 'Unexpected groups scope count')['id']
    models = api('client-scopes/' + sid + '/protocol-mappers/models')
    check(len(models) == 1 and mapper_ok(models, SCOPE['protocolMappers'][0]),
          'Conflicting groups scope. No existing mapper was changed.')
    for expected in CLIENTS:
        name = expected['clientId']
        path = 'clients?clientId=' + name
        rows = api(path)
        if not rows:
            api('clients', expected)
            rows = api(path)
        cid = one(rows, 'Unexpected client count for ' + name)['id']
        actual = api('clients/' + cid)
        for field in ('clientId', 'enabled', 'publicClient', 'standardFlowEnabled', 'implicitFlowEnabled',
                      'directAccessGrantsEnabled', 'serviceAccountsEnabled', 'fullScopeAllowed',
                      'redirectUris', 'webOrigins', 'protocol', 'clientAuthenticatorType'):
            check(actual.get(field) == expected[field], name + ' configuration mismatch on ' + field)
        check(set(expected['defaultClientScopes']) <= set(actual.get('defaultClientScopes', [])),
              name + ' missing required scopes')
        for k, v in expected['attributes'].items():
            check(actual.get('attributes', {}).get(k) == v, name + ' attribute mismatch')
        for item in expected['protocolMappers']:
            check(mapper_ok(actual.get('protocolMappers', []), item), name + ' mapper mismatch')
        print('Verified disabled client', name)
    print('QA checks complete. No application enabled.')


if __name__ == '__main__':
    try:
        run(session())
    except error.HTTPError as exc:
        sys.exit('Keycloak HTTP ' + str(exc.code) + ' at ' + parse.urlsplit(exc.url).path)
    except Exception as exc:
        sys.exit('Stopped safely: ' + type(exc).__name__)
