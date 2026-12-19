# Nobara clone runtime

This directory vendors the MIT-licensed `Eldian-Network/Nobara` repository at
commit `e711418700d34ef7ea651b483f9f76ac5345853c` (retrieved from the upstream
`master` branch on 2026-11-02). The upstream source and its MIT license are
retained here.

Videl starts one supervised subprocess per `clone_profile: "nobara"` record.
Each process receives only its clone token, owner, API credentials, log channel,
and Mongo connection settings; its working directory and Mongo database
namespace are clone-specific (`VidelNobaraClone_<bot_id>`). Mutable files such as
role assignments, trivia state, logs and downloads live under that clone's working
directory; fonts/resources are shared read-only source assets. The shared Mongo URI
is still governed by the host's database permissions, and a subprocess is not
an OS/container security boundary. Videl's controller and File Store remain separate. Existing File Store records continue on the File Store worker;
new clone registrations use Nobara, and restoration preserves the saved mode.
Unknown historical modes are still neither converted nor started.

The upstream configuration module has been replaced with environment-driven,
clone-scoped settings so upstream sample credentials and service-owner IDs are
not inherited. The hard-coded owner in the couple module now uses the configured
clone owner. The upstream `admin/eval.py` and `admin/git.py` entry points are
not loaded: arbitrary Python execution and self-updating a shared checkout are
unsafe in a multi-user host. All other upstream modules are loaded by the clone
runtime. Optional ARQ, OpenAI and Genius integrations remain unconfigured unless
the host operator explicitly supplies `NOBARA_ARQ_API_KEY`, `NOBARA_BRAINSHOP_KEY`,
`NOBARA_OPENAI_KEY` or `NOBARA_LYRICS_GENIUS_TOKEN`. The chatbot feature stays
inactive with a clear reply when its BrainShop key is not configured; its API key
is never embedded in the source. No separate `pyrofork` is installed; Nobara
runs in `/app/nobara_venv`, which exposes Videl's existing WzGram-compatible
Pyrogram API through system site packages while keeping
Nobara's additional dependency versions separate. `Python-ARQ` is installed
without its Pyrogram dependency to avoid replacing WzGram. Additional module
dependencies are in `requirements-runtime.txt`.
