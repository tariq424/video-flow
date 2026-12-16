# Postmortems

Items to revisit when nothing is running. The newest item comes first.

## PM-001: Flow's "New project" button moved (2026-12-15) - OPEN

**What happened.** Job `20261215_011838_000` (render `20261215_030042`, the Sam Altman video) sent its Flow shots and stopped with `Blocker: no 'New project' button on Flow's home page`. Flow had been redesigned: the home page now has a prompt box, an Upload (`add`) button and quick actions, and "New project" moved into the **Projects** view.

There was also a latent risk. The old selector list ended with a bare `button:has-text('add')`. On the new page that button is **Upload**, so it could have opened the upload dialog instead of a project.

**Impact.** The job did not stop. Flow failures are caught and the run went on with the local STAGE stand-ins and the last nets. But the shots meant for Flow (recurring characters and Veo moments) never tried the checked AI still rungs, so they got weaker stand-ins than they had to.

**Fix (PR "Flow: find New project in the Projects view; fall back to the AI rungs").**
- `flow_automation.new_project_button()` looks on the page first, then opens Projects and looks again. It never clicks the Upload `add` button. All three callers use it: `send_prompt`, `agent_batch_generate` and `topic_video._new_project`.
- Shots that went straight to Flow and did not come back now climb the AI still rungs (Cloudflare, Bing, Grok, ImageBot, STAGE, stylized) before the last nets. Shots that had already climbed them before Flow are not redone. The owner's words: "flow is not the only tool in our arsenal. use fallback on rungs if flow fails".
- Verified on 2026-12-15 with a small live batch. It created a new project, sent ONE Agent message with 2 stills and got both, titled S01 and S02, in 74 s. Mocked tests are in `tests/test_flow_fallback.py`.

**To revisit (when idle).**
1. Flow's UI will move again. Look for a sturdier way to open a project, for example a direct "new project" URL or the Projects view as the first stop, and a quick daily smoke check that only opens a project and sends nothing. It should warn before a job finds out the hard way.
2. Watch the next real topic run that uses Flow: confirm the log shows `opened Flow's Projects view` or a direct hit, and that no shot ends on a lit card because Flow failed.
3. Consider a Flow health flag. After a Flow failure in one job, the next job could skip Flow straight to the rungs until a smoke check passes, so no job waits on a broken Flow.
