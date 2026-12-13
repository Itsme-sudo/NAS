# NAS Dashboard

A lightweight, self-hosted NAS and Android control dashboard for Termux.

NAS Dashboard provides a browser-based file manager for Android shared storage,
live system status, and optional device controls powered by Termux:API. It runs
as a single Python server with no third-party Python dependencies.
use tailscale for ssh and private Access from anywhere over internet


<p>
  <h2>Termux :</h2><a href="https://f-droid.org/repo/com.termux_1022.apk">[Termux](https://f-droid.org/repo/com.termux_1022.apk)
</p>
<p>
  <h2>termux api :</h2><a href="https://f-droid.org/repo/com.termux.api_1003.apk
">[Termux-API](https://f-droid.org/repo/com.termux.api_1003.apk)
</p>
<p>
  <h2>Tailscale :</h2><a href="https://f-droid.org/repo/com.tailscale.ipn_299393140.apk
">[Tailscale](https://f-droid.org/repo/com.tailscale.ipn_299393140.apk)
</p>


<p>

  <img src="uploads/prev.png"  height="700px" width="750px" >
  <h1>Preview</h1>
</p>  
## Features

 NAS file manager

- Browse the Android shared storage directory
- Search files and folders
- Upload files with a configurable size limit
- Download files and view supported media inline
- Create folders
- Delete files or folders
- Grid and list views
- Dark and light themes
- Live CPU, memory, storage, network, uptime, and service status

### Android controls

- Battery status and live battery level
- Camera information and photo capture
- Microphone recording
- Flashlight control
- Wi-Fi information
- Volume levels
- Available sensor information
- Open or close common apps

> Hardware controls are restricted to the phone itself by default.

## Requirements

- Android with [Termux](https://termux.dev/)
- Python
- Termux storage access
- The separate Termux:API app for battery, camera, microphone, Wi-Fi, sensor,
  volume, torch, and app controls

Termux:API is not the same as the `termux-api` package. Install both.

## Installation

Install Python and the Termux:API package:

```sh
pkg update
pkg install python termux-api
```

Install the separate Termux:API app from F-Droid or Google Play, then grant it
the Android permissions required for the features you intend to use.

Grant Termux access to shared storage:

```sh
termux-setup-storage
```

Copy or clone this project into:

```text
~/storage/NAS/nas-dashboard
```

Start from the project directory:

```sh
cd ~/storage/NAS/nas-dashboard
python server.py --set-password
python server.py
```

The password must be at least 10 characters. The username is `nas`.

## Usage

When the server starts, open:

- NAS file manager: `http://127.0.0.1:8080/`
- Android control centre: `http://127.0.0.1:8080/android`

To access the dashboard from another device on the same network, use the
Wi-Fi address printed by the server, for example:

```text
http://192.168.1.100:8080/
```

Keep Termux running while using the dashboard. It is recommended to run:

```sh
termux-wake-lock
```

## Command-line options

Set the password:

```sh
python server.py --set-password
```

Listen only on the phone:

```sh
python server.py --local-only
```

Use a custom port:

```sh
python server.py --port 9090
```

Allow camera, microphone, torch, and app controls from remote devices:

```sh
python server.py --remote-hardware
```

Options can be combined:

```sh
python server.py --local-only --port 9090
python server.py --remote-hardware --port 8080
```

## Environment variables

The following variables override the default paths and server settings:

| Variable | Default | Description |
|---|---|---|
| `NAS_SHARED` | `~/storage/shared` | Shared storage root |
| `NAS_UPLOADS` | `~/storage/shared/uploads` | Default upload directory |
| `NAS_WEB` | `<project>/www` | Directory containing the web pages |
| `NAS_HOST` | `0.0.0.0` | Server bind address |
| `NAS_PORT` | `8080` | Server port |
| `NAS_MAX_UPLOAD_MB` | `200` | Maximum upload size in MB |
| `NAS_REMOTE_HARDWARE` | `0` | Set to `1` to allow remote hardware controls |
| `NAS_PASSWORD` | unset | Dashboard password |

Example:

```sh
NAS_PORT=9090 NAS_MAX_UPLOAD_MB=500 python server.py
```

## Security

- All pages and APIs require HTTP Basic authentication.
- The dashboard user is fixed as `nas`.
- Passwords are stored with owner-only file permissions in
  `~/.nas-dashboard/password`.
- Camera, microphone, and flashlight controls are blocked for remote requests
  unless `--remote-hardware` is set or `NAS_REMOTE_HARDWARE=1`.
- Only allow remote hardware access on a trusted network.
- Use HTTPS or a VPN when traffic crosses an untrusted network. This server is
  intended for local network use and does not provide TLS itself.
- Shared-storage paths are resolved and constrained to the configured storage
  root.
- Critical project, storage, upload, and web directories are protected from
  deletion.

## App controls

The default allowlist supports:

- YouTube
- Chrome
- WhatsApp
- Android Settings

App controls can only use the app IDs and launcher activities explicitly listed
in `APPS` near the top of `server.py`.

## Project structure

```text
~/storage
  |-- /NAS
        |-- /nas-dashboard
              |-- server.py          # HTTP server and API
              |-- www/
              |     |-- index.html     # NAS file manager
              |     |-- android.html   # Android controls
              |-- uploads/           # Default local upload directory
              |-- README.md
```

## Troubleshooting

### No password set

Create or reset the password:

```sh
python server.py --set-password
```

### Shared storage not found

Run:

```sh
termux-setup-storage
```

Then allow storage permission in Android and restart the server.

### Termux:API command is missing or times out

Install the package:

```sh
pkg install termux-api
```

Install the separate Termux:API app and grant the required Android permissions.
Use the **Termux:API check** card on the Android control page to identify
missing commands.

### Camera or microphone does not work remotely

Restart the server with:

```sh
python server.py --remote-hardware
```

Remote hardware controls can also be enabled with
`NAS_REMOTE_HARDWARE=1`.




```
<h31>file strcture</h31>
NAS/
├── nas-dashboard/
│   ├── server.py
│   └── www/
│       ├── index.html
│       └── android.html
├── uploads/
└── README.md
```
