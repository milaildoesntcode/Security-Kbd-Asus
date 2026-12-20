# Network Control Protocol

Disabled by default. Enable in `/etc/security-kbd-asus/kbd-color.conf`:

```ini
listen_enabled=1
listen_protocol=udp
listen_port=7777
listen_addr=127.0.0.1
```

`listen_protocol` is `udp`, `tcp` or `http`. One listener runs at a time.

The listener is started once, when the daemon starts. A change to any of these four
keys takes effect after a service restart
(`sudo systemctl restart security-kbd-asus.service`); the `RELOAD` command does not
re-bind the listener.

## Security

- The control port has **no authentication**. Anything that can reach it can send
  commands and read the status, which includes the names of other logged-in users.
- Keep `listen_addr=127.0.0.1`. Other local users and programs on the same machine can
  still reach a loopback port.
- If `listen_addr` is not a loopback address, the daemon logs a warning that the
  unauthenticated control port is reachable from the network.
- Commands only set a cosmetic manual override. An override can never hide a security
  state (see [Overrides and priority](#overrides-and-priority)).

If the listener cannot bind its address and port, the daemon logs a one-line error and
keeps running without the listener.

## Overrides and priority

`COLOR` and `STATE` set a **manual override**. There is one override at a time; a new
`COLOR` or `STATE` replaces it.

The daemon displays the highest-priority item that is active:

1. `locked`
2. `elevated`
3. `flash`
4. `other_user`
5. manual override
6. fade back to normal
7. `normal`

An override is therefore only displayed while the real state would be fade or normal.
Its timer keeps running while it is hidden by a higher state.

## Commands

The same commands are used over UDP and TCP. Every UDP datagram and every TCP line gets
exactly one reply line. That includes an empty one: an empty or whitespace-only
datagram or line is answered with `ERR empty`.

| Command | Reply on success | Error replies |
| --- | --- | --- |
| `COLOR R G B [seconds]` | `OK color R G B` | `ERR bad color`, `ERR bad duration` |
| `STATE <name> [seconds]` | `OK state <name>` | `ERR unknown state`, `ERR bad duration` |
| `CLEAR` | `OK cleared` | |
| `RELOAD` | `OK reloaded` | |
| `STATUS` | `OK ` followed by compact JSON | |
| anything else | | `ERR unknown command` |
| empty command (UDP datagram or TCP line) | | `ERR empty` |

### COLOR

```text
COLOR <r> <g> <b> [seconds]
```

Sets the manual override to an RGB color. `r`, `g` and `b` must be integers; values
outside 0..255 are clamped to that range. Anything else is `ERR bad color`.

Example:

```text
COLOR 40 120 255 5
OK color 40 120 255
```

### STATE

```text
STATE <name> [seconds]
```

Sets the manual override to the configured color of a state. It does not change the
real state. `name` must be one of:

```text
normal elevated flash locked other_user stopped
```

Any other name is `ERR unknown state`.

Example:

```text
STATE other_user 10
OK state other_user
```

### seconds

`seconds` is optional for `COLOR` and `STATE`. It must parse as a finite number with
`0 <= seconds <= 86400`; anything else (including negative values, `nan` and `inf`) is
`ERR bad duration`.

If `seconds` is `0` or omitted, the override is indefinite: it stays set until `CLEAR`,
`RELOAD`, or a service restart.

### CLEAR

```text
CLEAR
OK cleared
```

Drops any manual override.

### RELOAD

```text
RELOAD
OK reloaded
```

Re-reads the config file and drops any manual override.

Colors, timings and the other settings take effect at once. The listener settings are
the exception: `RELOAD` does not re-bind the listener, so a change to `listen_enabled`,
`listen_protocol`, `listen_port` or `listen_addr` only takes effect after a service
restart. Until then the daemon keeps listening where it was.

### STATUS

```text
STATUS
```

Replies with `OK ` followed by one line of compact JSON. The JSON is strictly valid
(it never contains `NaN` or `Infinity`). Example:

```text
OK {"state":"normal","rgb":[40,220,40],"locked":false,"elevated":false,"other_user":false,"other_users":[],"override_active":false,"override_rgb":null,"override_remaining":null,"fade_seconds":15.0,"flash_seconds":1.0,"poll":1.0,"listen_enabled":true,"listen_protocol":"udp","listen_port":7777,"listen_addr":"127.0.0.1"}
```

The order of the keys is not significant.

| Key | Value |
| --- | --- |
| `state` | Label of what is displayed: `locked`, `elevated`, `flash`, `other_user`, `override`, `fade NN%` (`NN` = progress in percent) or `normal` |
| `rgb` | `[r, g, b]` currently displayed |
| `locked` | `true` if the session is locked |
| `elevated` | `true` if a root shell started through sudo is open |
| `other_user` | `true` if another user has an active login session |
| `other_users` | Array of those user names |
| `override_active` | `true` if a manual override is set and not expired, even if a higher state currently hides it |
| `override_rgb` | `[r, g, b]` of the manual override, or `null` if there is none |
| `override_remaining` | Seconds left as a number for a timed override; `null` if the override is indefinite or there is none |
| `fade_seconds` | Config value in use |
| `flash_seconds` | Config value in use |
| `poll` | Config value in use |
| `listen_enabled` | Config value as last loaded (see the note below) |
| `listen_protocol` | Config value as last loaded (see the note below) |
| `listen_port` | Config value as last loaded (see the note below) |
| `listen_addr` | Config value as last loaded (see the note below) |

`locked`, `elevated` and `other_user` report the real state even while `state` shows
something else.

The four `listen_*` keys report the config file as it was last loaded, not the socket
the daemon is bound to. The two differ after a `RELOAD` that picked up a changed
listener setting: `STATUS` then shows the new values while the daemon still listens on
the old address and port, until the service is restarted.

## UDP

Send one command per datagram. A trailing newline is allowed. The daemon reads
datagrams of up to 4096 bytes and sends the reply line back to the sender as one
datagram. An empty or whitespace-only datagram is answered with `ERR empty`.

## TCP

Send newline-terminated commands. The daemon answers each line with one
newline-terminated reply line, in the order the lines were sent. A connection can
carry several commands.

A blank or whitespace-only line is a line like any other and is answered with
`ERR empty`, so a client can always count one reply per line it sent.

A carriage return before the newline is ignored. A last command without a terminating
newline is run when the client closes its sending side of the connection; if only
whitespace is left at that point, nothing more is sent.

A line that has the form of an HTTP request line (two words followed by `HTTP/` and a
digit, such as `POST /x HTTP/1.1`) closes the connection at once, without a reply and
before any later line is run. This keeps a web page from using a browser to send
commands to the line protocol.

Limits:

- A connection that is idle for 30 seconds is closed.
- A line longer than 4096 bytes closes the connection.
- At most 16 connections are served at the same time; further connections are closed
  immediately.

## HTTP

| Request | Success |
| --- | --- |
| `GET /status` | `200`, body is the `STATUS` JSON |
| `POST /color` | `200`, body `{"result": "OK color R G B"}` |
| `POST /state` | `200`, body `{"result": "OK state <name>"}` |
| `POST /clear` | `200`, body `{"result": "OK cleared"}` |
| `POST /reload` | `200`, body `{"result": "OK reloaded"}` |

`GET` requests never change state. `/color`, `/state`, `/clear` and `/reload` are
`POST` only: a `GET` on any of them returns `405` with the header `Allow: POST`.
`/status` is `GET` only: a `POST` to it returns `405` with `Allow: GET`. Any other path
returns `404`, and any method other than `GET` and `POST` returns `501` (this includes
`HEAD`, so `curl -I` does not work).

### Response format

- The `GET /status` body is the same compact JSON as the `STATUS` command, without the
  `OK ` prefix.
- Every other body, including every error, is a JSON object with the single key
  `result`. Its value is the reply text of the line protocol (`OK ...` or `ERR ...`).
  The daemon writes it as shown above, with a space after the colon, and ends it with
  a newline. Parse the body as JSON instead of comparing it byte for byte: the
  whitespace is not significant.
- The daemon answers with `HTTP/1.0` and closes the connection after each response, so
  send one request per connection.
- All responses to a request with an `HTTP/1.0` or `HTTP/1.1` request line carry
  `Content-Type: application/json` and `Content-Length`.
- A request line without an HTTP version (HTTP/0.9 style, for example
  `GET /status`), or one the server cannot parse, is answered with the JSON body only:
  no status line and no headers. The reply is sent once the empty line that ends the
  request has arrived (`GET /status` followed by two line breaks); a request line
  alone gets no reply and the connection is closed after the 5-second limit. The
  request checks below still apply to it, and such a request can only be a `GET`, so
  it cannot change state. Ordinary HTTP clients never send this form.

### Request checks

These are applied to **every** request, whatever its method, before it is routed, as a
defense against web pages in a browser (CSRF and DNS rebinding):

- A request that carries an `Origin` header is refused with `403`.
- The host part of the `Host` header (port removed, IPv6 brackets handled) must be an
  IP address literal or `localhost` (case-insensitive). Any other host name is refused
  with `403`. A request without a `Host` header is allowed.

So address the daemon by IP address, for example `http://127.0.0.1:7777/`, not through
a DNS name.

### POST /color

Requires `Content-Type: application/json` (parameters such as `; charset=utf-8` are
allowed). Any other content type returns `415`. Form-encoded bodies and query-string
parameters are not accepted.

The body must be a JSON object:

```json
{"r": 40, "g": 120, "b": 255, "seconds": 5}
```

- `r`, `g`, `b`: required JSON integers (`true`/`false` are not accepted).
- `seconds`: optional JSON number (`true`/`false` are not accepted).

The values then follow the same rules as the `COLOR` command. The response is `200`
with `{"result": "OK ..."}`, or `400` with `{"result": "ERR ..."}` if the body is not
valid JSON, is not an object, has a missing or wrongly typed field, or the command
returns an error.

### POST /state

Same content-type rule as `POST /color`. The body must be a JSON object:

```json
{"name": "other_user", "seconds": 10}
```

- `name`: required JSON string, one of the state names listed under `STATE`.
- `seconds`: optional JSON number (`true`/`false` are not accepted).

The response is `200` with `{"result": "OK ..."}` or `400` with
`{"result": "ERR ..."}`, as for `POST /color`.

### POST /clear

No body is needed. Drops any manual override.

### POST /reload

No body is needed. Re-reads the config file and drops any manual override. As with the
`RELOAD` command, the listener is not re-bound (see [RELOAD](#reload)).

### Limits

- A `POST` without `Content-Length` is treated as having an empty body.
- A `Content-Length` that is not an integer, or is negative, returns `400`.
- A `Content-Length` above 4096 returns `413`; the body is not read.
- Each connection has a 5 second socket timeout, and a request has 5 seconds in total
  to arrive. A request that is not complete by then is dropped: the connection is
  closed without a response.
- At most 16 connections are served at the same time; further connections are closed
  immediately.

### Status codes

| Code | When |
| --- | --- |
| `200` | Request accepted; for `POST` the body holds the `OK ...` result |
| `400` | Bad `Content-Length`, invalid JSON body, wrong field types, or the command returned `ERR ...` |
| `403` | `Origin` header present, or `Host` is neither an IP address nor `localhost` |
| `404` | Any path other than `/status`, `/color`, `/state`, `/clear` and `/reload` |
| `405` | `GET` on a `POST`-only path (`Allow: POST`), or `POST /status` (`Allow: GET`) |
| `413` | `Content-Length` above 4096 |
| `415` | `POST /color` or `POST /state` without `Content-Type: application/json` |
| `501` | Any method other than `GET` and `POST`, including `HEAD` |

A request that the HTTP server rejects while reading it gets the matching error code
instead, also with an `ERR ...` result body: `414` for a request line that is too
long, `431` for a header line that is too long or for too many headers.

### Examples

```bash
curl http://127.0.0.1:7777/status
curl -X POST -H 'Content-Type: application/json' -d '{"r":40,"g":120,"b":255,"seconds":5}' http://127.0.0.1:7777/color
curl -X POST -H 'Content-Type: application/json' -d '{"name":"other_user","seconds":10}' http://127.0.0.1:7777/state
curl -X POST http://127.0.0.1:7777/clear
curl -X POST http://127.0.0.1:7777/reload
```
