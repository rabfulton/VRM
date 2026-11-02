# Physics profiles belong to avatars

The Physics tab controls the loaded avatar's spring motion and clothing. Values
stay the same through manual playback, automatic idles, gestures and walking.
Loading a different avatar restores that model's profile, or app defaults if it
has none. Adjustments are live; use **Save for this avatar** to keep them for
subsequent loads and application restarts.

**Restore app defaults** restores every Physics control and clears the current
avatar's saved values. It does not affect other models, animation properties,
loop timing, global foot-planting preference or model-authored VRM spring data.
If the profile cannot be updated, reset reports an error and leaves live values
unchanged. **Restart simulation** is separate: it reinitializes chain positions
without changing settings or saved profiles.

| Setting | App default |
| --- | --- |
| Arm collisions for skirts/clothing | Enabled |
| Stiffness / drag / gravity multipliers | 1 / 1 / 1 |
| Clothing spring profile | Disabled |
| Clothing stiffness / drag / gravity | 0.35 / 1.2 / 1 |
| Clothing taper | 0.6 |

Multipliers apply to the rig's authored spring parameters; a gravity multiplier
of 1 does not invent a gravity force where the model specifies none. Startup,
model loading and reset use the same defaults.

## Storage and old animation tuning

Profiles are in `<renderer-settings-path>.physics.json`, normally
`~/.config/domovushka/renderer.cfg.physics.json`. The renderer's `--settings` /
`VRM_SETTINGS_PATH` override selects the profile store as well. Writes are atomic
and user-private; model files and source libraries do not need to be writable.
Profiles use canonical absolute model paths, so symlink aliases share a profile,
while separately copied model files have separate profiles. Managed imports keep
stable paths across application restarts. Moving a model to a new path starts
with defaults; save its settings again at the new location.

Legacy `spring.*` values in animation `.cfg` sidecars are retained but no longer
applied or written by physics controls. They are not automatically migrated:
different animations could hold contradictory values for the same model. Set the
desired values once and save for the avatar. Animation flags, loop seam timing,
floor-contact permission, comments and other sidecar data remain intact.

Floor-contact permission remains animation-specific because sitting, lying and
walking need different contact behavior. Loop timing also remains with its clip.
The global foot-planting switch and transition duration/group factors are separate
Animation-tab controls.

The native API provides `save_physics`, `reset_physics` and
`save_animation_tuning`. The compatible `save_tuning` action saves the model's
physics plus the current clip's seam timing in their respective stores.
