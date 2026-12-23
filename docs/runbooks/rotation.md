# Runbook: Uploader certificate rotation (ADR-006)

An expired cert kills the uploader silently — `check-auth` (hourly timer)
alarms first; rotate before the alarm. App registrations support MULTIPLE
simultaneous certificate credentials, so rotation is dual-cert: provision
new, verify, remove old. Zero downtime.

## Procedure

1. Generate a NEW keypair (keep the old one untouched):

   ```bash
   openssl req -x509 -newkey rsa:2048 \
     -keyout ~/certs/arachne-uploader-key-NEXT.pem \
     -out ~/certs/arachne-uploader-NEXT.cer -days 730 -nodes \
     -subj "/CN=arachne-uploader-local"
   # azure-identity wants cert+key in ONE pem:
   cat ~/certs/arachne-uploader-NEXT.cer ~/certs/arachne-uploader-key-NEXT.pem \
     > ~/certs/arachne-uploader-NEXT.pem
   chmod 600 ~/certs/arachne-uploader-key-NEXT.pem ~/certs/arachne-uploader-NEXT.pem
   # azurerm wants a pfx (only needed if terraform runs locally):
   openssl pkcs12 -export -out ~/certs/arachne-uploader-NEXT.pfx \
     -inkey ~/certs/arachne-uploader-key-NEXT.pem -in ~/certs/arachne-uploader-NEXT.cer \
     -passout pass:arachne-local
   ```

2. Register the NEW cert via az CLI (the CLI flow replaces the portal;
   `--cert` takes a base64-DER file — see bootstrap.md):

   ```bash
   python3 -c "import base64; from cryptography import x509; from cryptography.hazmat.primitives.serialization import Encoding; cert=x509.load_pem_x509_certificate(open('/home/ryomen/certs/arachne-uploader-NEXT.cer','rb').read()); open('/tmp/next.b64','w').write(base64.standard_b64encode(cert.public_bytes(Encoding.DER)).decode())"
   az ad app credential reset --id <uploader-client-id> --append --cert @/tmp/next.b64
   ```
   Both certs are now valid.

3. Point the uploader at the new cert: set `ARACHNE_CERT_PATH` to
   `~/certs/arachne-uploader-NEXT.pem` in
   `~/.config/systemd/user/arachne-uploader.service`, then:

   ```bash
   systemctl --user daemon-reload
   systemctl --user restart arachne-uploader
   uv run arachne check-auth          # must print: auth: ok
   ```

4. Confirm ingestion resumed (`uv run arachne stats`, watch backlog drain),
   then delete the OLD certificate in the portal (its row, not the local PEM
   until you are sure nothing else uses it).

5. Record the next expiry (`openssl x509 -enddate -noout -in <cert>`),
   and add a calendar reminder ~30 days ahead. The expiry is also visible in
   the portal's certificate list.

## Failure modes

- If `check-auth` alarms and no new cert is ready: the uploader keeps rows in
  RETRYING with backoff — nothing is lost, the outbox buffers everything, and
  the trigger keeps emitting. Provision the new cert, restart, the backlog
  drains.
- Never delete the only valid cert while the uploader runs; dual-cert order
  above prevents this.
