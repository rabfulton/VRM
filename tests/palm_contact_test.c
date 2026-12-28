#include "palm_contact.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

static float distance(const GltfNode *a, const GltfNode *b) {
  float sum = 0;
  for (int i = 12; i < 15; ++i) {
    float x = a->world_matrix[i] - b->world_matrix[i];
    sum += x * x;
  }
  return sqrtf(sum);
}

static void unchanged(GltfModel *model) {
  GltfNode before[8];
  memcpy(before, model->nodes, sizeof(before));
  palm_contact_apply(model);
  assert(memcmp(before, model->nodes, sizeof(before)) == 0);
}

int main(void) {
  char names[][32] = {"leftUpperArm",      "leftLowerArm",      "leftHand",
                      "leftIndexProximal", "rightUpperArm",     "rightLowerArm",
                      "rightHand",         "rightIndexProximal"};
  int bones[] = {0, 1, 2, 3, 4, 5, 6, 7}, roots[] = {0, 4};
  GltfNode nodes[8] = {0};
  SpringCollider palms[2] = {0};
  SpringColliderGroup groups[2] = {0};
  GltfModel model = {.nodes = nodes,
                     .node_count = 8,
                     .humanoid_bone_count = 8,
                     .humanoid_bones = bones,
                     .humanoid_names = names,
                     .scene_roots = roots,
                     .scene_root_count = 2,
                     .spring_colliders = groups,
                     .spring_collider_count = 2};
  for (int i = 0; i < 8; i++) {
    GltfNode *n = nodes + i;
    n->rotation[3] = n->base_rotation[3] = 1;
    n->scale[0] = n->scale[1] = n->scale[2] = 1;
    n->parent_index = i % 4 ? i - 1 : -1;
    if (i % 4 != 3) {
      n->children = &bones[i + 1];
      n->child_count = 1;
    }
  }
  for (int i = 0; i < 2; i++) {
    GltfNode *a = nodes + 4 * i;
    float side = i ? 1 : -1;
    a[0].translation[0] = .11f * side;
    a[1].translation[0] = .05f * side;
    a[1].translation[2] = -.18f;
    a[2].translation[0] = -.18f * side;
    a[2].translation[2] = -.12f;
    a[2].rotation[2] = -side * sqrtf(.5f);
    a[2].rotation[3] = sqrtf(.5f);
    a[3].translation[0] = side * .065f;
    a[3].rotation[2] = .6f;
    a[3].rotation[3] = .8f;
    palms[i] = (SpringCollider){
        .node = 4 * i + 2, .radius = .024f, .offset = {side * .03f, 0, 0}};
    groups[i] =
        (SpringColliderGroup){.collider_count = 1, .colliders = palms + i};
  }
  gltf_update_transforms(&model);
  assert(nodes[2].world_matrix[12] > nodes[6].world_matrix[12]);
  unchanged(&model); // no opt-in
  model.palm_contacts = true;
  model.spring_collider_count = 1;
  unchanged(&model); // missing right collider
  model.spring_collider_count = 2;
  bones[4] = -1;
  unchanged(&model); // missing upper arm
  bones[4] = 4;
  nodes[6].rotation[2] *= -1;
  gltf_update_transforms(&model);
  unchanged(&model); // parallel palms
  nodes[6].rotation[2] *= -1;
  nodes[6].translation[1] = .14f;
  gltf_update_transforms(&model);
  unchanged(&model); // passing at different heights
  nodes[6].translation[1] = 0;
  gltf_update_transforms(&model);
  float upper = distance(nodes, nodes + 1),
        lower = distance(nodes + 1, nodes + 2);
  palm_contact_apply(&model);
  assert(nodes[6].world_matrix[12] - nodes[2].world_matrix[12] >= .048f);
  assert(nodes[7].world_matrix[12] > nodes[3].world_matrix[12]);
  for (int i = 0; i < 8; i += 4) {
    assert(fabsf(distance(nodes + i, nodes + i + 1) - upper) < 1e-5f);
    assert(fabsf(distance(nodes + i + 1, nodes + i + 2) - lower) < 1e-5f);
    assert(fabsf(nodes[i + 3].rotation[2]) < 1e-5f);
  }
  puts("Palm contact tests passed");
  return 0;
}
