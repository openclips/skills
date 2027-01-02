# OpenClips

The domain vocabulary for the OpenClips video agent platform, covering multi-account tenancy, reusable creative styles, self-improving memory, and multi-platform content production.

## Language

### Tenancy & Structure

**Workspace**:
The billing, team membership, and privacy boundary shared by a person or organization.
_Avoid_: Tenant, Organization, Folder

**Account**:
A distinct channel, brand, or client identity inside a Workspace with its own voice, audience, Cast, Memory, and Boards.
_Avoid_: Profile, Brand, Channel, Project

**Brand**:
The logo, colours and typeface that a person confirmed once for an Account, which every new Board and film of it wears.
_Avoid_: Brand kit, Identity, Theme

**Board**:
An Account's working creative environment holding its visual Style, editing Manner, creative Playbook, References, and Cast; every Run is produced from one Board.
_Avoid_: Mood board, Theme, Workspace style

**Run**:
A single production effort for one output (such as a video, static post, carousel, or thumbnail) made from one Board.
_Avoid_: Job, Task, Execution

### Styles & Reusable Assets

**Catalog**:
The curated, platform-wide collection of global Style Packs, Formats, and platform size standards maintained by creators and synced to Workspaces.
_Avoid_: Library, Registry, Store

**Style Pack**:
A curated, platform-wide starting package bundling visual Style, mood References, editing Manner, and a creative Playbook that creators publish and Accounts fork into a Board.
_Avoid_: Global style, Shipped style, Template, Preset

**Starter Film**:
A finished film of ours in the Catalog, kept with the Plan, scenes, media and sound it was made from, that an Account brings in as a Run and changes into a film of its own.
_Avoid_: Template, Preset, Example project

**Style**:
The visual appearance of frames—how subjects are drawn or photographed, coloured, lit, and finished.
_Avoid_: Look, Aesthetic, Visual preset

**Manner**:
The temporal and structural character of outputs—cut rhythm, pacing, caption presentation, transitions, and sound energy.
_Avoid_: Edit profile, Vibe, Pacing preset

**Playbook**:
Reusable creative and production instructions that guide how a Style Pack or Board executes specific hooks, storytelling patterns, and content workflows.
_Avoid_: Instructions, Skill, Prompt guide

**Cast**:
The recurring identities belonging to an Account or Board—characters, presenters, places, props, and exact brand assets such as logos or product screens.
_Avoid_: Assets, Elements, Roster

**Layout**:
A universal, brand-neutral visual arrangement of elements on a static frame or video screen that inherits colours and fonts from the active Board.
_Avoid_: Template, Device, Screen preset

**Kit**:
The platform's bundled collection of rendering resources—Layouts, desktop fonts, sound effects, and local runtime assets—shared across all Workspaces and rendering engines.
_Avoid_: Skill kit, Template folder, Asset bundle

**Join**:
A drawn passage from the Kit that covers the cut between two shots, such as a block that both shots share or a sheet that slides across.
_Avoid_: Transition, Wipe, Effect

**Reference**:
A picture, video, or audio clip supplied as visual or rhythmic inspiration, tagged with its ownership rights.
_Avoid_: Sample, Source, Inspiration

**Presenter Mode**:
An Account's default on-screen presence and narration strategy—real person, virtual figure, faceless narrator, or user-supplied footage only.
_Avoid_: Avatar mode, Host type, Voice mode

**Presenter Take**:
An audio-driven talking-head video performance of a Cast figure delivering spoken lines in sync with a voice track.
_Avoid_: Avatar video, Lipsync clip, Talking-head render

**Voice Sample**:
A short recording that a Cast member owns, sent with each clip in which the member speaks to say how the voice sounds and never what it says.
_Avoid_: Voice reference, Voice clone, Audio source

**Prompt Profile**:
A generation model's declarative translation rules that adapt a Board's Style, Cast references, and realism direction to that model's syntax and visual tendencies.
_Avoid_: Prompt hack, Model override, Hardcoded prompt

**Consent**:
A recorded, verifiable authorization from a real person covering the use of their face or voice within a Workspace.
_Avoid_: Permission, Release, Attestation

### Learning & Production

**Memory**:
Compact, curated long-term preferences and constraints learned for a specific User or Account from explicit inputs and Verdicts.
_Avoid_: Notes, History, Context dump

**Reflection**:
The learning step triggered after a Verdict or user correction that consolidates Memory and proposes targeted patches to a Board's Style, Manner, or Playbook.
_Avoid_: Auto-update, Retraining, Auto-summary

**Verdict**:
A person's explicit judgment on a finished output or Board item, recorded in their own words alongside part-level ratings.
_Avoid_: Review, Score, Feedback log

**Format**:
A named content shape for a target platform (such as YouTube long-form, YouTube Shorts, Instagram Reels, Stories, Posts, Carousels, or TikTok) defining dimensions, safe areas, and structural rules.
_Avoid_: Content type, Recipe, Layout

**Estimate**:
The quoted generation cost and external data disclosure presented for approval before any paid work starts.
_Avoid_: Quote, Price, Invoice

**Agent Tool**:
One named thing that OpenClips does to a file or link a person already has, giving back a finished file from one command, with no Board and no Run.
_Avoid_: Job, Recipe, Utility, Mini app

**Spoken Part**:
One stretch of speech in a film with a script of its own, such as a clip in which a guest answers, a voice-over or a recording, read from its own transcript and placed where the film plays it.
_Avoid_: Speech track, Dialogue clip, Voice segment

**Semantic Anchor**:
A named point or range embedded in a spoken script that projects onto timeline seconds after speech alignment so visuals, graphics, and sound reflow with the words.
_Avoid_: Cue tag, Word bookmark, Timing macro
