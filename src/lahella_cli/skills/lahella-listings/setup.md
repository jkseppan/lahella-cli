# Setting up a data folder

Read when the folder has no `auth.yaml` or no `events.yaml`.

1. The human registers the organisation at <https://www.lahella.fi/forms/create-group> and finds its group ID: logged in at <https://hallinta.lahella.fi>, the `_key` in the organisation's link on <https://hallinta.lahella.fi/en-GB/groups>.

2. Install the tool and the browser that `lahella login` drives:

   ```bash
   uv tool install --with-executables-from playwright lahella-cli
   playwright install chromium
   ```

3. Make the folder. It is meant to be a git repository:

   ```bash
   mkdir listings && cd listings && git init
   lahella init                # asks the e-mail and the group ID
   ```

   Without a terminal: `printf '%s\n%s\n' "$EMAIL" "$GROUP_ID" | lahella init`. `init` writes `auth.yaml` (e-mail and group ID, no secrets), `lahella-schema.json`, `example.yaml`, and a `.gitignore` that covers `auth.yaml`, `auth.yaml.lock` and `lahella-schema.json`.

4. The human runs `lahella login` in their own terminal and types the password. Then `lahella auth` must print `Authentication successful!`.

5. Get the listings that exist:

   ```bash
   lahella download -o events.yaml
   lahella validate
   lahella push --dry-run      # expect "Title: no changes" for each, exit 0
   git add .gitignore events.yaml && git commit -m "Download the listings"
   ```

   - If the dry run lists differences right after a download, do not push: show them to the human.
   - `validate` may report problems that are already on the server, such as courses that are over. They do not block later pushes of other edits; mention them to the human.
   - With no listings yet, copy `example.yaml` to `events.yaml`, edit it, and follow "Add an activity" in [SKILL.md](SKILL.md).

6. `lahella install-skill` puts this skill into the folder, so that an assistant started there finds it. `example.yaml` can be deleted once `events.yaml` exists. A folder `deleted/` appears after the first deletion: keep it, it holds the only copy of what was deleted.

7. Optional, and only if the human wants it: move values that repeat across events into anchors under `defaults:` (see [yaml-format.md](yaml-format.md)). This changes the file but not its meaning, so the dry run must still exit 0 afterwards.
