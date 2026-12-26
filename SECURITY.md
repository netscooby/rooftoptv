# Security reporting

Rooftop TV is intended for a trusted LAN or access-controlled private VPN.
Viewing and DVR management are shared and login-free. The optional Settings
password is not per-user authorization. Use HTTPS or a VPN for encrypted password
transport. See the
[access model](docs/INSTALL.md#access-model-and-deployment-scope) and
[lost-password recovery](docs/MAINTENANCE.md#recover-a-lost-admin-password).

## Report privately

Use [GitHub private vulnerability reporting](https://github.com/netscooby/rooftoptv/security/advisories/new)
to send vulnerability details privately. If the form is unavailable, request a
private reporting channel in an issue without including vulnerability details.
Do not post exploit details, credentials or private logs in public issues or discussions.

Include the affected Rooftop TV version/commit, deployment type, impact,
reproduction steps and sanitized logs. Remove passwords, tokens, DeviceAuth,
personal names, device serials, private hostnames/addresses and viewing history.
Use synthetic examples where possible. Reports against the latest release and
current main branch are most useful.
