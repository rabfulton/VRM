# Motion and contact behaviour

For screen movement and MCP motion jobs, see [horizontal walking](locomotion.md).

## Implementation

The local reference avatar has six skirt chains referencing only thigh collider
groups, leaving sixteen arm/hand colliders unused for skirt motion. The runtime
augments named skirt/dress/coat/cloth chains with arm volumes, without editing
the asset or assigning those volumes to unrelated hair chains. Where an arm has
no authored collider, humanoid mappings provide conservative capsule proxies.
Studio's Physics tab exposes the policy switch, volume counts and contact residuals.

Spring simulation runs at 120 Hz with a bounded accumulator. Reference-rate damping
and forces no longer depend on render FPS. Collider motion is interpolated over
catch-up steps, collider/joint radii account for node scale, authored zero gravity
is preserved, and long stalls reset velocity. Contact projection iterates while
preserving bone length. Garment contacts test bone segments against assigned
thigh/body volumes as well as arm volumes. Tail-only thigh checks leave gaps
between skirt joints that expose the legs during movement. Hair retains its
authored tail contacts and assignments. Contact
corrections avoid injecting their push-out displacement into the next velocity.
Garment segments have a 35-degree bending limit relative to their unsimulated
attachment-space rest directions. Using the already bent parent as that reference
would accumulate bends down the chain and still let a front panel fold upward.
The reference follows the animated attachment, including reclining poses; hair
is unrestricted. Contact projection solves the collision circle and bending cone
together where feasible. Incompatible body/arm volumes remain reported as overlaps
rather than forcing the fabric inside out.
Volumes containing a shaft's anchored root are unsolvable without moving the
body or the attachment. Both body and arm contacts fall back to the movable tip
in this case; the shaft
overlap remains visible in the diagnostics without rotating the skirt back and
forth in an attempt to escape.

On the first visible animated frame, tails and velocity history are initialized
from the sampled pose. Offscreen entrance placement must not be interpreted as
physical travel from the model's bind pose, which can otherwise pull a skirt
sideways before the character has begun moving. Later animation transitions
retain spring continuity.

Animation transitions use the ozz sampler with a separate local-pose correction
layer in `src/transition.c`. Each transition records the blended animation-layer
pose and outgoing linear/angular/scale velocity before foot IK. Relative offsets
decay to zero position, velocity and acceleration at completion. To prevent
overshoot when interrupting fast actions, the velocity contribution eases toward
a limit of 5 cm in translation and 0.25 radians in rotation per joint. These
limits apply only to the extra motion carried into the new clip. Quaternion log/exp and the
SO(3) Jacobian handle rotation offsets. The target animation keeps its own playback
clock; transitions advance in unpaused real update time, independently of playback
speed. Seeking cancels the transition and resets velocity history. Reload snapshots
include velocities and are validated against node identity and skeleton mapping.

Normal actions begin at their authored start. The previous hips/head-only pose
matcher could start much later in a clip and has been removed. The old weighted
fade could fall back toward rest pose for low destination weights; group settings
now multiply transition duration rather than destination influence. All groups
arrive at the full target pose. A factor of 0 switches that group immediately;
0.5 halves its duration, 1 uses the master duration, and 2 doubles it. Factors are
captured at transition start so changing a slider cannot jump a transition midway.
Default master duration is 0.45 seconds; automatic durations are bounded to 0.2–0.8
seconds. Legacy animation sampling still switches immediately.

## Loop seams

When ozz repeats a clip, it samples the exact end and start poses and their
velocities. The correction starts at the fraction of the frame that fell after
the wrap. It can run underneath a transition between actions without restarting
that transition or changing the playback clock.

**Loop seam blend (s)** defaults to 0.45 seconds. Clips whose endpoints already
match within the automatic loop tolerance use up to 0.10 seconds to smooth small
pose and velocity differences. For short clips the base duration is capped at
half a pass to leave room for group multipliers. Setting the slider to zero
disables seam correction on the next wrap. Saved per-animation times still apply.

A turn can finish standing still a few centimetres from its starting point.
Returning the hips that distance in a short fade pulls against planted feet.
For clips at least two seconds long with quiet endpoints, similar hip heights
and a horizontal gap between 5 mm and 25 cm, the renderer aligns the next
pass with the previous landing. It eases that offset to zero across the pass.
Each repeat uses the same measured gap, so the avatar cannot drift farther
each time. This changes the horizontal path during repeats. The first pass,
one-shots and explicit seeks use the original clip coordinates.

## Air movement for spring chains

Set `extras.vrmOverlay.airResponse` on the first joint node of a VRM spring
chain to a number greater than 0 and at most 1. Higher values give the tips
more sway during animation playback. Missing or out-of-range values leave
the chain unaffected. Vespa uses this for hair only.

The breeze runs on the 120 Hz spring clock. It builds over half a second,
continues through animation loops and fades over a third of a second on
pause so the chains can settle. This is a Domovushka extension. Other
viewers can still simulate the authored VRM springs. Check the node extras
after re-exporting a model, since editors may discard them.

## Palm contact during claps

An avatar can opt into the renderer's palm correction by setting the boolean
`extras.vrmOverlay.palmContacts` on the root glTF object to `true`.
The solver expects metre units, unit scale, direct upper arm → forearm → hand
chains, mapped humanoid fingers and authored sphere colliders on both wrists.
In hand space, both palms face −Y and the fingers extend along −X on the
left and +X on the right. The rest pose should have open fingers.

For nearby hands with opposing palms and similarly directed fingers, the
renderer measures signed separation along the palm normals. This preserves
the order of the hands even if a sample lands past contact. It opens the
fingers toward their rest pose, fits the wrists to the two collider surfaces
and solves both elbows without changing limb lengths. It skips unreachable
targets. The correction runs after transition history capture and before the
spring step. Seeking and bounds sampling use the same pose correction.

This applies to clapping gestures within the solver's reach. Crossed arms,
interlaced fingers and object grasps are outside its scope. The garment
collision setting controls the springs separately. The flag is specific to
Domovushka and may need restoring after re-export from a modelling tool.

## How to review

Restart the renderer and Studio after rebuilding. Use the ozz backend in Studio's
Animation tab. Try transitions between Relax, restless_arms, push_left and push_right.
The playback panel reports transition progress. Physics shows named garment-chain
and arm-volume counts, contacts and residual overlaps in model units displayed as
millimetres (VRM uses metres). Toggle garment/arm collisions for comparison; the
arm-overlap diagnostic measures those proxies even with the policy disabled.
The policy is session state and is not saved into animation tuning files.

`make test` runs deterministic synthetic tests for sphere/capsule shaft contact,
missing arm assignments, generated arm volumes, scaled radii, zero gravity,
30/60/144 Hz equivalence, long stalls, opposite bone directions, and impossible
anchored-root contacts, including shallow root overlaps, thigh contacts between
skirt particles, inverted garments, accumulated chain bends and rotated attachments.
It also tests transition endpoints, rotation/translation
velocity continuity, quaternion signs, clip reload, interruption/restart,
half-speed timing, seeking, group settings and target-clock synchronization.
`make test-sanitize` instruments these tests with ASan/UBSan.

`make test-ui` exercises every local animation against the actual renderer and
samples sustained Relax/restless-arms/push poses after transitions complete. This measures skeleton proxies, not arbitrary skinned triangles. Assets are
supplied locally; see [test setup](development.md).

`make test-springs` checks the bundled avatar with the real loader and animation/IK
pipeline in a hidden OpenGL window. It exercises moving colliders, checks finite,
length-preserving joints, then measures residual skirt movement after settling
in bind and selected animation poses. For a local avatar/motion, run e.g.
`make test-springs SPRING_MODEL=test2.vrm SPRING_ANIMATION=animation/Relax.vrma`.
`SPRING_TIME=1` selects the frozen pose in seconds. The check fails if a garment
joint still moves by more than 1 mm per 120 Hz step after eight seconds of settling;
reported overlap measures collision proxies, not mesh triangles.

For visual checks, `build/tests/asset-preview MODEL ANIMATION TIME OUTPUT.ppm motion`
replays the motion and springs up to the requested time. A numeric final argument
instead settles the selected pose for that many seconds. A further optional
argument selects render FPS (10–240, default 60) to check catch-up steps. Spring
previews use the renderer/Studio default orientation and a front camera; previews
without springs use auto correction. Fresh-clip previews do not reproduce all
startup/idle transition history. Check the live Studio sequence too: collision
counters and a stable pose alone cannot establish that skirt panels stay covered.

## Remaining work

- Garment surfaces between sparse spring chains can still intersect an arm, even
  when all bone proxies are clear. Full mesh contact needs garment panels or a
  simulation mesh mapped to the skinned surface; collider tuning alone cannot
  guarantee it.
- Animation currently owns the arms. A pose/IK contact pass is needed when the
  arm should stop or change its trajectory rather than move the clothing.
- Flat-floor foot contacts now use leg IK ([foot planting](foot-planting.md)). Root-motion extraction,
  uneven surfaces and authored contact metadata remain open.
- Fixed-step endpoint interpolation reduces missed contacts but is not continuous
  mesh collision detection. Very fast motion and incompatible collider layouts
  need dedicated swept-contact cases.
- Asset parsing/conversion still blocks the renderer during loads. Animation
  caching/preparation should move off the render thread for larger clips.
- Garment recognition currently uses conventional names. A chain inspector and
  per-model overrides are needed for models with nonstandard naming or geometry.

## Foot planting and automatic lip sync

`src/foot_lock.cpp` now observes raw target foot motion, then applies leg IK after
transition corrections. Contacts keep an ankle position/orientation anchor and
release smoothly for steps/lifts/turns. A bounded pelvis correction and clip-entry
retarget-height calibration accommodate standing clips whose feet otherwise sit
above the bind floor. See [foot planting](foot-planting.md) for precise rules, diagnostics and limitations.
Transition snapshots exclude IK corrections so they cannot be applied twice.
Knee planes follow the blended pose, leg corrections fade with contact influence,
and pelvis reach adjustments use a critically damped response. Regression fixtures
check knee flips and pelvis continuity through restarts, pauses and clip reloads.
Gravity remains in the authored spring-bone system; it does not replace contacts.

Lip-sync analysis now starts enabled. Audio-file and streamed PCM playback drive
the mouth without an enable command. Studio's switch was removed; the low-level
`lip_sync_enable` API remains for compatibility and debugging. The default test
checks that voice PCM produces visemes without configuration and silence clears them.
