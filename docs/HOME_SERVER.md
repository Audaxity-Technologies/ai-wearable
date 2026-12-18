# Running Audaxity on a spare laptop

Free hosting that stays up. The spare laptop runs the server and Postgres,
plugged in with the lid shut. Tailscale, a free private network, lets your
phone reach it from anywhere.

**Why not a free cloud?** Free web tiers sleep after about 15 minutes and
have 512 MB of memory, less than the search model needs. Free Postgres
plans are deleted (Render, about 30 days) or paused after a week unused
(Supabase). A sleeping server misses uploads and the nightly profile
refresh. Oracle Cloud's Always Free machine is big enough, but needs a card
to sign up and is often out of capacity.

## Steps

**On this laptop** (stop the API first, so nothing changes mid-copy):

    powershell -ExecutionPolicy Bypass -File backend\scripts\home_server\1_pack_on_this_laptop.ps1 -Out E:\audaxity-move

`E:` is a USB drive. The bundle holds `backend.env`, which contains your
API keys: move it by hand only.

**On the spare laptop:**
1. Install Python 3.14 (tick "Add to PATH"), PostgreSQL 18 and Tailscale,
   each from its official site. Sign in to Tailscale.
2. As Administrator:

       powershell -ExecutionPolicy Bypass -File E:\audaxity-move\Hello\backend\scripts\home_server\2_install_on_home_laptop.ps1 -Bundle E:\audaxity-move

   psql asks for the `postgres` password you chose while installing.
   At the end, the script prints the address to put in the app.
3. Delete the bundle from the USB drive.

**On the phone:**
1. Install Tailscale from the Play Store and sign in with the same account.
2. In Audaxity, go to Settings and set the server to the printed address.

The phone reaches the laptop from anywhere: home Wi-Fi, mobile data or
another network. The traffic is encrypted end to end by Tailscale.

## What the install script changes

- Copies Audaxity to `C:\Audaxity`.
- Starts the server at boot as the scheduled task "Audaxity API". The task
  restarts the server if it stops. Logs go to `C:\Audaxity\backend\logs\api.log`.
- On mains power: the laptop never sleeps, and closing the lid does nothing.
- Port 8000 is open to Tailscale addresses only, not to the internet or
  the local Wi-Fi.

## Afterwards

- **Updating the code:** copy new code over `C:\Audaxity`, then restart the
  "Audaxity API" task in Task Scheduler.
- **The old laptop:** once the app works through the new address, stop
  the API here. Otherwise two servers would hold two diverging copies of
  your memory.
