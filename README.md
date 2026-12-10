# Chess Software

Self-hosted tournaments (round robin, Swiss, Schackfyran) and game analysis for a club or event network.

## Running

```sh
docker compose up -d --build
```

- `http://<this computer's address>:8000`: the app
- `https://<this computer's address>:8443`: the same app over https (needed for the result scanner's camera, see below)

Logins are signed with a random key made on the first start and kept in `data/secret_key`
(in the Docker volume). Keep that file private; deleting it logs everyone out. To use a key
of your own, set `SECRET_KEY` in `.env`.

## Scanning results with a camera

Print the pairings of a round (**Print pairings** on the round, admins/arbiters) and cut out the slips.
Each board has three QR codes: under White = White wins (3-1 in Schackfyran), middle = draw (2-2),
under Black = Black wins (1-3). Accounts with the **functionary** role (and arbiters and admins) open
**Scan results**, press **Start camera**, and hold one code inside the square. The result is saved at once.
A different result that is already saved is never overwritten without asking.

Browsers only give a web page the camera over **https** (or on `http://localhost`). For phones and
other computers, open the https address:

1. Put this computer's network address in `.env` and run `docker compose up -d`:
   ```
   HTTPS_ADDRESS=192.168.0.10
   ```
   `ipconfig` on Windows or `ip addr` on Linux shows the address. Give the computer a fixed address in the router.
   If the address changes, or you move the app to another computer, update this line.
2. On the phone, open `https://192.168.0.10:8443`. The first time, the browser warns that the
   connection isn't private, because the certificate comes from this server, not a public authority.
   Choose *Advanced → Proceed*, or install `https://192.168.0.10:8443/root.crt` on the device to trust it permanently.

Over plain http the scanner still works with **Take a photo**: the phone's camera app takes a picture and the code is read from it.
