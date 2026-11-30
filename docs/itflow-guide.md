# Deals Alert: beginner guide

**What it is:** a little robot that watches deal sites for the stuff you want and yells at you when the price is right.
**Where:** https://deals.cyberpunkx.ca (LAN: http://10.40.45.210:8093)
**Runs on:** Docker Swarm stack `deals-alert`, pinned to CP-DOCKER-SWARM-01 (SQLite on a local volume).
**Backups:** nightly at 03:00 to `/mnt/gluster/backups/deals-alert`, last 14 kept.
**Login:** user `admin`. First login ever is `admin` / `admin`, and the app makes you pick a new password straight away. Save that password in Vaultwarden (entry "Deals Alert").

## Make your first alert

1. Open the site and log in.
2. Click **+ New alert**.
3. In **What are you hunting?** type the product, for example `32 inch curved gaming monitor`.
4. Type a **Max price** like `400`. Optional: a **Min price** like `150` so cables and stands don't sneak in.
5. Leave **Country** on **Canada** (or pick another).
6. In **Exclude words**, add things you don't want: `refurbished, arm, mount, used`.
7. Under **Where to look**, tick the sources. *Deal forums* is free and always on.
8. Under **How to yell at you**, fill in an email, a phone number (`+1...`) and/or an ntfy topic.
9. Click **Create alert and search now**. Wait a few seconds and refresh.

## Read the results

- Every match shows the price, the store, and a link. Click the title to open the deal.
- **Hide** removes a match you don't care about (it won't alert you again).
- **Search now** runs the alert immediately instead of waiting for the schedule.
- **Pause** stops the alert without deleting it.

## When nothing shows up

- Change **Match** to *Most words* so one missing word doesn't kill a result.
- Raise the max price a bit. Fantasy prices find fantasy deals.
- Deal forums only list things people posted. Add a SerpApi key (Google Shopping) to search store prices directly.

## Admin bits

- Change your password any time: click your username (top right).
- Forgot it? Add `RESET_ADMIN_PASSWORD=1` to the env file, re-run the deploy, log in with `admin` / `admin`, pick a new password, then delete that line and re-run the deploy again.

- Keys and SMTP/SMS settings live in `/home/claude/projects/deals-alert/deals-alert.env` on SWARM-01 (chmod 600). After changing it, re-run the deploy (Swarm only reads env_file on deploy, `docker service update --force` does NOT reload it): `docker stack deploy --with-registry-auth -c /home/claude/projects/deals-alert/deals-alert.yml deals-alert`.
- Settings page shows which sources and channels are configured, has a **Send test** button and a **Back up now** button.
- Restore a backup: stop the service (`docker service scale deals-alert_app=0`), copy the chosen `deals-*.db` over `deals.db` in the `deals-alert_deals-alert-data` volume, scale back to 1.
