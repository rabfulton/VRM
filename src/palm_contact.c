/* Pose-space contact for avatars with flat hand colliders. Spring collisions
 * alone only constrain spring tails, never the wrists sampled from a VRMA. */
#include "palm_contact.h"
#define CGLM_ALL_UNALIGNED
#include <cglm/cglm.h>
#include <string.h>

/* Tip the open hands slightly inwards to bring the fingers together. */
static const float palm_sine = 0.183f;
static const float palm_cosine = 0.983113f;

typedef struct {
  GltfNode *upper, *lower, *hand;
  float depth;
  versor upper_q, lower_q, hand_q;
} Arm;

static GltfNode *bone(GltfModel *m, const char *name) {
  for (int i = 0; i < m->humanoid_bone_count; i++) {
    int n = m->humanoid_bones[i];
    if (n >= 0 && n < m->node_count && !strcmp(name, m->humanoid_names[i]))
      return m->nodes + n;
  }
  return NULL;
}

static bool arm_valid(GltfModel *m, Arm *arm) {
  if (!arm->upper || !arm->lower || !arm->hand ||
      arm->lower->parent_index != arm->upper - m->nodes ||
      arm->hand->parent_index != arm->lower - m->nodes ||
      arm->upper->is_spring_bone || arm->lower->is_spring_bone ||
      arm->hand->is_spring_bone)
    return false;
  /* In the opt-in bind pose both palms face local -Y. Use the supporting
   * plane of the authored sphere patch, including offsets from the wrist. */
  for (int g = 0; g < m->spring_collider_count; g++) {
    SpringColliderGroup *group = &m->spring_colliders[g];
    for (int i = 0; i < group->collider_count; i++) {
      SpringCollider *c = group->colliders + i;
      if (c->node == arm->hand - m->nodes && !c->is_capsule && c->radius > 0)
        arm->depth = fmaxf(arm->depth, c->radius - palm_cosine * c->offset[1] +
                                           palm_sine * fabsf(c->offset[0]));
    }
  }
  return arm->depth > 0 && arm->depth < 0.06f;
}

static float ramp(float lo, float hi, float x) {
  float t = glm_clamp((x - lo) / (hi - lo), 0, 1);
  return t * t * (3 - 2 * t);
}

static bool world_rotation(GltfNode *node, versor q) {
  mat4 m;
  memcpy(m, node->world_matrix, sizeof(m));
  for (int i = 0; i < 3; i++)
    if (fabsf(glm_vec3_norm2(m[i]) - 1) > 0.001f)
      return false;
  if (glm_mat4_det(m) < 0.999f)
    return false;
  glm_mat4_quat(m, q);
  glm_quat_normalize(q);
  return true;
}

static void relative_rotation(versor parent, versor world, versor local) {
  versor inv;
  glm_quat_inv(parent, inv);
  glm_quat_mul(inv, world, local);
  glm_quat_normalize(local);
}

/* Reconstruct the elbow on the intersection circle of the two rigid limb
 * segments. Project the animated elbow onto that circle to retain its bend. */
static bool fit_arm(Arm *arm, vec3 offset, vec3 outward, float weight,
                    float side) {
  float *a = arm->upper->world_matrix + 12, *b = arm->lower->world_matrix + 12;
  float *c = arm->hand->world_matrix + 12;
  vec3 ab, bc, axis, pole, target, new_ab, new_bc;
  glm_vec3_sub(b, a, ab);
  glm_vec3_sub(c, b, bc);
  glm_vec3_add(c, offset, target);
  glm_vec3_sub(target, a, axis);
  float u = glm_vec3_norm(ab), v = glm_vec3_norm(bc), d = glm_vec3_norm(axis);
  if (d <= fabsf(u - v) + 1e-5f || d >= u + v)
    return false;
  glm_vec3_scale(axis, 1 / d, axis);
  glm_vec3_scale(axis, -glm_vec3_dot(ab, axis), pole);
  glm_vec3_add(pole, ab, pole);
  if (glm_vec3_norm2(pole) < 1e-8f)
    return false;
  float along = (d * d + u * u - v * v) / (2 * d);
  glm_vec3_scale(axis, along, new_ab);
  glm_vec3_scale_as(pole, sqrtf(fmaxf(0, u * u - along * along)), pole);
  glm_vec3_add(new_ab, pole, new_ab);
  glm_vec3_scale(axis, d, new_bc);
  glm_vec3_sub(new_bc, new_ab, new_bc);

  versor upper, lower, hand, parent, swing, aligned, upper_world, lower_world;
  if (!world_rotation(arm->upper, upper) ||
      !world_rotation(arm->lower, lower) || !world_rotation(arm->hand, hand))
    return false;
  versor inverse;
  glm_quat_inv(arm->upper->rotation, inverse);
  glm_quat_mul(upper, inverse, parent);
  glm_vec3_normalize(ab);
  glm_vec3_normalize(bc);
  glm_vec3_normalize(new_ab);
  glm_vec3_normalize(new_bc);
  glm_quat_from_vecs(ab, new_ab, swing);
  glm_quat_mul(swing, upper, upper_world);
  glm_quat_from_vecs(bc, new_bc, swing);
  glm_quat_mul(swing, lower, lower_world);
  vec3 forward, tilted;
  glm_vec3_copy(arm->hand->world_matrix, forward);
  glm_vec3_scale(outward, -glm_vec3_dot(forward, outward), tilted);
  glm_vec3_add(tilted, forward, forward);
  glm_vec3_scale_as(forward, palm_sine * side, forward);
  glm_vec3_scale(outward, palm_cosine, tilted);
  glm_vec3_add(tilted, forward, tilted);
  glm_quat_from_vecs(arm->hand->world_matrix + 4, tilted, swing);
  glm_quat_mul(swing, hand, aligned);
  versor hand_world;
  glm_quat_slerp(hand, aligned, weight, hand_world);
  relative_rotation(parent, upper_world, arm->upper_q);
  relative_rotation(upper_world, lower_world, arm->lower_q);
  relative_rotation(lower_world, hand_world, arm->hand_q);
  return true;
}

static void apply_arm(GltfModel *m, Arm *arm, float weight) {
  glm_quat_copy(arm->upper_q, arm->upper->rotation);
  glm_quat_copy(arm->lower_q, arm->lower->rotation);
  glm_quat_copy(arm->hand_q, arm->hand->rotation);
  /* Open curled fingers as the palms meet. Leave unmapped attachments alone. */
  for (int i = 0; i < m->humanoid_bone_count; i++) {
    int n = m->humanoid_bones[i];
    for (int j = 0; j < 3 && n >= 0 && n < m->node_count; j++) {
      n = m->nodes[n].parent_index;
      if (n != arm->hand - m->nodes)
        continue;
      GltfNode *finger = &m->nodes[m->humanoid_bones[i]];
      if (!finger->is_spring_bone) {
        versor q;
        glm_quat_slerp(finger->rotation, finger->base_rotation, weight, q);
        glm_quat_normalize_to(q, finger->rotation);
      }
      break;
    }
  }
}

void palm_contact_apply(GltfModel *m) {
  if (!m || !m->palm_contacts)
    return;
  Arm l = {.upper = bone(m, "leftUpperArm"),
           .lower = bone(m, "leftLowerArm"),
           .hand = bone(m, "leftHand")};
  Arm r = {.upper = bone(m, "rightUpperArm"),
           .lower = bone(m, "rightLowerArm"),
           .hand = bone(m, "rightHand")};
  if (!l.hand || !r.hand || l.hand == r.hand)
    return;
  vec3 delta, lateral, normal, tangent;
  float *lw = l.hand->world_matrix, *rw = r.hand->world_matrix;
  glm_vec3_sub(rw + 12, lw + 12, delta);
  if (glm_vec3_norm2(delta) > 0.20f * 0.20f || !arm_valid(m, &l) ||
      !arm_valid(m, &r))
    return;
  glm_vec3_sub(r.upper->world_matrix + 12, l.upper->world_matrix + 12, lateral);
  glm_vec3_normalize(lateral);
  /* Signed distance along the opposing normals survives even a whole hand
   * crossing the other between samples. No dependence on clip name or FPS. */
  glm_vec3_sub(rw + 4, lw + 4, normal);
  glm_vec3_normalize(normal);
  float gap = glm_vec3_dot(delta, normal);
  glm_vec3_scale(normal, -gap, tangent);
  glm_vec3_add(delta, tangent, tangent);
  float gate = ramp(0.45f, 0.80f, glm_vec3_dot(normal, lateral)) *
               ramp(0.10f, 0.38f, -glm_vec3_dot(lw + 4, rw + 4)) *
               ramp(0.25f, 0.70f, -glm_vec3_dot(lw, rw)) *
               (1 - ramp(0.077f, 0.113f, glm_vec3_norm(tangent))) *
               (1 - ramp(0.10f, 0.15f, -gap));
  float weight = gate * (1 - ramp(0.091f, 0.181f, gap));
  if (weight <= 0)
    return;
  float depth = l.depth + r.depth;
  vec3 offset, opposite;
  glm_vec3_scale(normal, 0.5f * fmaxf(0, depth - gap) * weight, offset);
  glm_vec3_muladds(
      tangent, -0.28f * weight * (1 - ramp(depth, depth + .04f, gap)), offset);
  glm_vec3_negate_to(normal, opposite);
  if (!fit_arm(&r, offset, normal, weight, 1))
    return;
  glm_vec3_negate(offset);
  if (!fit_arm(&l, offset, opposite, weight, -1))
    return;
  apply_arm(m, &l, weight);
  apply_arm(m, &r, weight);
  gltf_update_transforms(m);
}
