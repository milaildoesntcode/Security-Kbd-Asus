# Network Control Protocol

Disabled by default. Enable in `/etc/security-kbd-asus/kbd-color.conf`:

```ini
listen_enabled=1
listen_protocol=udp
listen_port=7777
listen_addr=127.0.0.1
```

## UDP / TCP

Send a newline-terminated text command. The daemon replies with a newline-terminated
status line.

### Set a temporary RGB color

```text
COLOR <r> <g> <b> [seconds]
```

Example:

```text
COLOR 40 120 255 5
```

If `seconds` is `0` or omitted, the override stays active until `RELOAD` or service restart.

### Set a named state color

```text
STATE <name> [seconds]
```

`name` must be one of:

```text
normal elevated flash locked other_user degraded
```

Example:

```text
STATE other_user 10
```

### Status

```text
STATUS
```

Returns `OK` followed by compact JSON.

- `override_remaining` is `null` for an override without a time limit.
- `degraded` is `true` while sudo events may be getting lost; `degraded_reason` is then
  `"journal not readable"` or `"journal dropping messages"`, otherwise `null`.

### Reload config / clear override

```text
RELOAD
```

## HTTP

### GET /status

Returns compact JSON status.

### GET /color

```text
/color?r=40&g=120&b=255&seconds=5
```

### POST /color

JSON body:

```json
{"r": 40, "g": 120, "b": 255, "seconds": 5}
```

Form body is also accepted.

### POST /reload

Reloads config and clears the temporary override.
