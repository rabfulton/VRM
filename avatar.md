# Create a custom VRM avatar

Use this workflow to turn a character reference into an animated avatar for
domovushka, with body movement, blinking and speech. The tools can be driven by
an AI coding assistant with access to your local files and terminal.

## Tools

| Tool | Purpose |
| --- | --- |
| [Blender](https://www.blender.org/download/) | Inspect and edit the mesh, weights, skeleton, facial shape keys and materials. |
| [VRM Add-on for Blender](https://vrm-addon-for-blender.info/en-us/) | Map humanoid bones, bind facial expressions and export VRM. Install a release compatible with your Blender version. |
| [Meshy MCP server](https://github.com/meshy-dev/meshy-mcp-server) | Generate a textured mesh from a reference and request body rigging. Requires Node.js and a Meshy account with API access and credits. |
| An assistant with local file access and Blender Python execution | Run the workflow and inspect renders. Blender MCP is optional; Blender's command-line Python interface is sufficient. |
| A reference image or character sheet | Defines the design. An image generation/editing tool is optional for preparing a clearer reference. |

Configure Meshy using its [official integration instructions](https://docs.meshy.ai/en/api/ai).
The stdio server command is `npx -y @meshy-ai/meshy-mcp-server`; supply
`MESHY_API_KEY` through your MCP client's local environment/secret settings.
Verify the connection with a free balance check before generation.

The Foxy prototype used Blender 5.2.1, VRM Add-on 4.10.3 and Meshy MCP 0.6.6.
Its textured Meshy 7.1 generation cost 30 credits and body rigging cost 5.
Those are the costs of this example; check current prices and approve a budget
before submitting your own tasks. Facial work was performed locally in Blender.

## Prepare the reference

Use one full-body character on a plain background, with the entire head, hands,
feet and any tail visible. A T-pose or relaxed A-pose makes limb separation clear.
For multiple views, keep the proportions, outfit and pose consistent.

Clothing should leave room for movement: a flared skirt with floor clearance,
openings for the legs and no trailing fabric is easier to animate than a tight
floor-length gown. Keep a tail clear of the legs and garment where possible.
These choices help, but walking and sitting still need deformation checks.

## Prompt to give your assistant

Replace the bracketed fields, provide your reference image, and paste this:

```text
Create a rigged VRM avatar for domovushka from [REFERENCE IMAGE PATH].
Save the working files and final deliverables under [OUTPUT DIRECTORY].

Character: [SPECIES, COLORS, FACE, OUTFIT AND OTHER DEFINING FEATURES].
Use the reference as a design guideline. You may simplify details or alter
clothing to improve rigging, movement and real-time rendering while preserving
the character's identity. Keep hands and feet separate, avoid floor-dragging
fabric, and leave clearance around the legs and any tail.

Use the connected Meshy MCP for generation and body rigging. Use Blender Python
or Blender MCP for local editing and the VRM Add-on for export. Inspect the
available tools and installed versions before starting.

My maximum Meshy budget is [CREDIT BUDGET]. Present the model, settings and cost
before paid operations, then work within the approved scope. Do not buy extra
variants, remeshing or animations without approval. Record task IDs immediately.
If a create request times out, check task history and the balance before any
retry; resume an existing task rather than creating a duplicate.

Start with one textured Meshy 7.1 image-to-3D generation: standard geometry,
T-pose, a roughly 30,000-polygon remesh target, 4K base-color texture, and GLB
output. A remeshed GLB may triangulate and contain more triangles than the
polygon target. Inspect the result before requesting the body rig. Download
the rigged GLB and any included walk/run motions; do not pay for those motions
again if they are already included.

In Blender, inspect the front, side and back. Remove unrelated helper objects,
correct humanoid mappings using the actual bone hierarchy, and check skin
weights, scale, orientation and floor height. Test the included walk motion.
Inspect hands, skirt openings, hidden legs and tail attachment. Give tails or
other appendages appropriate bones and weights if they need independent motion.

A body rig is not a facial rig. Add actual geometry-moving shape keys for
Blink_L, Blink_R, A, I, U, E and O. If the eyes and closed mouth are painted onto
the mesh, refine the topology as needed and build an opening mouth with an
interior rather than adding empty expression names. Keep the neutral face
closed and the eyes open. Check full and partial blinks, independent winks,
every vowel, and a combined blink-plus-speech pose for tearing or clipping.

Export VRM 0.x for domovushka's current humanoid and expression loader. Bind
blink to both eyelid keys, blink_l and blink_r to their respective eyelids, and
a/i/u/e/o to the corresponding muzzle and mouth shape keys. Use continuous
weights, and reset all expression weights to zero before saving and exporting.

Use portable materials with embedded textures on the first UV channel
(TEXCOORD_0). Bake Blender-only shader effects to textures when necessary.
Keep a complete editable .blend master with its textures packed.

Set the creator to [CREATOR NAME]. Set the rights to [DESIRED LICENSE AND USAGE
PERMISSIONS]. Use CC0, Everyone, and Allow for commercial, violent and sexual
usage only if I have selected fully permissive terms for my avatar.

Deliver the final .vrm, editable .blend, any separate motion files and a short
report of costs, checks and remaining limitations. Re-import the exported VRM
and verify that every required expression has valid binds and visibly moves
geometry. Test the avatar in domovushka when available. Report honestly which
checks ran and which features still need work.
```

For a fox resembling this example, the character description can be:

```text
An elegant adult anthropomorphic orange fox with a cream muzzle and cheek
tufts, pointed ears, expressive almond-shaped eyes, a purple bow tie, a black
sweetheart bodice, long black gloves, a loose ankle-length flared black skirt
with side openings, simple low-heeled black shoes, and a large orange tail with
a cream tip. Use smooth stylized surfaces and readable colors. Preserve the
fox muzzle; keep the skirt and tail clear of the floor and walking legs.
```

## Check the result in domovushka

Import the final VRM through Studio's **Choose / import avatar…** dialog, then
select **Use avatar**. Check automatic blinking, speech lip sync and a walking
animation. A character that loads successfully can still have missing facial
bindings or poor clothing weights. See [avatar imports](docs/avatars.md) for
details. Updated source files do not replace previously imported copies;
import and select the revised file to test an update.

## Foxy example: creator and rights

The accompanying Foxy avatar's creator metadata is **GPT-6.1-Sol**. Its VRM 0.x
metadata permits everyone to use it, with commercial, violent and sexual usage
set to **Allow**, and distribution set to **CC0**. CC0 permits copying,
modification and redistribution, including commercial use, without an
attribution requirement. The creator field remains descriptive metadata.
See the [CC0 1.0 Universal deed](https://creativecommons.org/publicdomain/zero/1.0/).

For your own avatar, choose its creator name and rights explicitly. The tool
licenses are separate from the rights attached to generated models and any
reference images or other assets you supply.
