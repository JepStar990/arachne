# Runbook: Uploader certificate rotation (ADR-006)

An expired cert kills the uploader silently — `check-auth` (hourly timer)
alarms first; rotate before the alarm. App registrations support MULTIPLE
simultaneous certificate credentials, so rotation is dual-cert: provision
new, verify, remove old. Zero downtime.

## Procedure

1. Generate a NEW keypair (keep the old one untouched):

   ```bash
   openssl req -x509 -newkey rsa:2048 \
     -keyout ~/certs/arachne-uploader-NEXT.pem \
     -out ~/certs/arachne-uploader-NEXT.cer -days 730 -nodes \
     -subj "/CN=arachne-uploader-local"
   chmod 600 ~/certs/arachne-uploader-NEXT.pem
   ```

2. Portal: arachne-uploader-local → Certificates & secrets → Upload
   certificate → the NEW `.cer`. Both certs are now valid.

3. Point the uploader at the new cert: set `ARACHNE_CERT_PATH` to the new PEM
   in the systemd unit, then:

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
