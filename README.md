# AI-Based Intelligent College Entrance System (Group 06)

Streamlit prototype with an automatic entrance camera.

## Streamlit
    https://college-entrance-system-s2mfelpvfxwehxeybjukxc.streamlit.app/

## Run
    pip install -r requirements.txt
    streamlit run app.py

The camera needs `localhost` or HTTPS, and a browser camera permission.

## How the automatic camera works
1. **Settings > Face Enrolment**: add 3-5 clear photos per student/staff member.
2. **Live Verification > Automatic Camera**: press START and keep the page open.
3. Every face is tracked across frames:
   - known person confirmed over several frames -> **Verified** entry logged automatically
   - uncertain face -> snapshot saved, case sent to **Manual Review**
   - stranger -> snapshot saved, case sent to **Manual Review**
4. Staff choose a decision in **Manual Review**, where the snapshot is shown.

Final entry decisions for uncertain people and strangers always stay with staff.
Snapshots are stored in `captures/` and deleted automatically after the retention period.

## Setup
Admin pages need a password, set in the app's **Secrets** (never in GitHub):

    [admin]
    password = "..."

The camera's TURN server settings go there too, under `[turn]`.

## Folders
| Folder | Contents |
|---|---|
| `face/` | Face recognition and the entrance camera |
| `uniform/` | Uniform detection, colours and photos |
| `id_card/` | Identity card detection (future work) |
| `misc/` | Login, database, backup and app pages |
