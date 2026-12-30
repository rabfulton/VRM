/*
 * VRM Overlay - Animator Implementation
 */

#include "animator.h"
#include "palm_contact.h"
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef VRM_USE_OZZ
#include "ozz_bridge.h"
static bool g_ozz_ready = false;
static bool g_ozz_enabled = false;
#endif

float g_anim_blend_time_default = 0.45f;
float g_anim_seam_blend_time_default = ANIM_DEFAULT_SEAM_SECONDS;
float g_anim_blend_group_factors[BLEND_GROUP_COUNT] = {
    1.0f, /* root */
    1.0f, /* spine */
    0.8f, /* head */
    0.9f, /* arms */
    0.7f, /* hands */
    1.0f, /* legs */
    1.0f, /* feet */
    0.5f, /* face */
    1.0f  /* other */
};

static bool animation_is_loopable(Animator *anim, int anim_idx);
static void prepare_floor_alignment(Animator *anim);

void animator_init(Animator *anim) {
  memset(anim, 0, sizeof(Animator));
  anim->speed = 1.0f;
  foot_lock_init(&anim->foot_lock);
  anim->current_animation = -1;
  anim->loop_remaining = 0;
  anim->current_animation_loopable = false;
}

void animator_cleanup(Animator *anim) {
  (void)anim;
#ifdef VRM_USE_OZZ
  g_ozz_ready = false;
  ozz_bridge_clear_model();
#endif
}

void animator_set_model(Animator *anim, GltfModel *model) {
  animator_cleanup(anim);
#ifdef VRM_USE_OZZ
  if (!model || model != anim->model) ozz_bridge_snapshot_invalidate();
#endif
  foot_lock_set_model(&anim->foot_lock, model);
  foot_lock_new_clip(&anim->foot_lock);
  anim->model = model;
  prepare_floor_alignment(anim);
  anim->loop_policy_set = false;
  anim->loop_allowed = true;
  anim->time = 0;
  anim->current_animation = (model && model->animation_count > 0) ? 0 : -1;
  anim->current_animation_loopable =
      (anim->current_animation >= 0)
          ? animation_is_loopable(anim, anim->current_animation)
          : false;
  anim->loop_remaining = (anim->current_animation_loopable) ? -1 : 0;

#ifdef VRM_USE_OZZ
  g_ozz_ready = g_ozz_enabled ? ozz_bridge_set_model(model) : false;
#endif
}

/* Linear interpolation */
static float lerp(float a, float b, float t) { return a + t * (b - a); }

/* Spherical linear interpolation for quaternions */
static void slerp(const float *a, const float *b, float t, float *out) {
  float dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3];

  float b2[4];
  if (dot < 0.0f) {
    dot = -dot;
    b2[0] = -b[0];
    b2[1] = -b[1];
    b2[2] = -b[2];
    b2[3] = -b[3];
  } else {
    b2[0] = b[0];
    b2[1] = b[1];
    b2[2] = b[2];
    b2[3] = b[3];
  }

  if (dot > 0.9995f) {
    /* Linear interpolation for very close quaternions */
    out[0] = lerp(a[0], b2[0], t);
    out[1] = lerp(a[1], b2[1], t);
    out[2] = lerp(a[2], b2[2], t);
    out[3] = lerp(a[3], b2[3], t);
  } else {
    float theta = acosf(dot);
    float sin_theta = sinf(theta);
    float wa = sinf((1.0f - t) * theta) / sin_theta;
    float wb = sinf(t * theta) / sin_theta;
    out[0] = wa * a[0] + wb * b2[0];
    out[1] = wa * a[1] + wb * b2[1];
    out[2] = wa * a[2] + wb * b2[2];
    out[3] = wa * a[3] + wb * b2[3];
  }

  /* Normalize */
  float len = sqrtf(out[0] * out[0] + out[1] * out[1] + out[2] * out[2] +
                    out[3] * out[3]);
  if (len > 0.0001f) {
    out[0] /= len;
    out[1] /= len;
    out[2] /= len;
    out[3] /= len;
  }
}

static void quat_mul(const float *a, const float *b, float *out) {
  out[0] = a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1];
  out[1] = a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0];
  out[2] = a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3];
  out[3] = a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2];
}

static void quat_inv(const float *q, float *out) {
  out[0] = -q[0];
  out[1] = -q[1];
  out[2] = -q[2];
  out[3] = q[3];
}

static void quat_rotate_vec(const float *q, const float *v, float *out) {
  float vq[4] = {v[0], v[1], v[2], 0.0f};
  float qinv[4];
  float t1[4], t2[4];
  quat_inv(q, qinv);
  quat_mul(q, vq, t1);
  quat_mul(t1, qinv, t2);
  out[0] = t2[0];
  out[1] = t2[1];
  out[2] = t2[2];
}

static void apply_global_anim_correction(GltfModel *model,
                                         GltfAnimation *anim) {
  if (!model || !anim)
    return;
  /* Check if correction quaternion is identity - skip if so */
  float *corr = model->anim_global_correction;
  if (corr[0] == 0.0f && corr[1] == 0.0f && corr[2] == 0.0f && corr[3] == 1.0f)
    return;

  float corr_inv[4];
  quat_inv(corr, corr_inv);
  for (int i = 0; i < model->node_count; i++) {
    uint8_t mask =
        (anim->node_mask && i < anim->node_mask_count) ? anim->node_mask[i] : 0;
    if (mask & 2) {
      float t1[4], t2[4];
      quat_mul(corr, model->nodes[i].rotation, t1);
      quat_mul(t1, corr_inv, t2);
      model->nodes[i].rotation[0] = t2[0];
      model->nodes[i].rotation[1] = t2[1];
      model->nodes[i].rotation[2] = t2[2];
      model->nodes[i].rotation[3] = t2[3];
    }
    if (mask & 1) {
      float v[3];
      quat_rotate_vec(corr, model->nodes[i].translation, v);
      model->nodes[i].translation[0] = v[0];
      model->nodes[i].translation[1] = v[1];
      model->nodes[i].translation[2] = v[2];
    }
  }
}

/* Find keyframe index for time t */
static int find_keyframe(const GltfAnimSampler *s, float t) {
  for (int i = 0; i < s->keyframe_count - 1; i++) {
    if (t >= s->input[i] && t < s->input[i + 1]) {
      return i;
    }
  }
  return s->keyframe_count - 2;
}

/* Sample animation at time t */
static void sample_animation(GltfModel *model, GltfAnimation *anim, float t) {
  for (int i = 0; i < model->node_count; i++) {
    GltfNode *node = &model->nodes[i];
    if (node->is_spring_bone)
      continue; /* Don't reset spring bones */
    node->translation[0] = node->base_translation[0];
    node->translation[1] = node->base_translation[1];
    node->translation[2] = node->base_translation[2];
    node->rotation[0] = node->base_rotation[0];
    node->rotation[1] = node->base_rotation[1];
    node->rotation[2] = node->base_rotation[2];
    node->rotation[3] = node->base_rotation[3];
    node->scale[0] = node->base_scale[0];
    node->scale[1] = node->base_scale[1];
    node->scale[2] = node->base_scale[2];
  }

  for (int i = 0; i < anim->channel_count; i++) {
    GltfAnimChannel *ch = &anim->channels[i];
    if (ch->target_node < 0 || ch->target_node >= model->node_count)
      continue;
    if (ch->sampler_index < 0 || ch->sampler_index >= anim->sampler_count)
      continue;

    GltfAnimSampler *s = &anim->samplers[ch->sampler_index];
    if (s->keyframe_count < 2)
      continue;

    GltfNode *node = &model->nodes[ch->target_node];
    // if (node->is_spring_bone) continue;

    /* Clamp time */
    float ct = t;
    if (ct < s->input[0])
      ct = s->input[0];
    if (ct > s->input[s->keyframe_count - 1])
      ct = s->input[s->keyframe_count - 1];

    int k = find_keyframe(s, ct);
    float t0 = s->input[k];
    float t1 = s->input[k + 1];
    float factor = (t1 > t0) ? (ct - t0) / (t1 - t0) : 0.0f;

    float *v0 = &s->output[k * s->output_stride];
    float *v1 = &s->output[(k + 1) * s->output_stride];

    switch (ch->path) {
    case GLTF_PATH_TRANSLATION:
      node->translation[0] = lerp(v0[0], v1[0], factor);
      node->translation[1] = lerp(v0[1], v1[1], factor);
      node->translation[2] = lerp(v0[2], v1[2], factor);
      break;
    case GLTF_PATH_ROTATION: {
      slerp(v0, v1, factor, node->rotation);
      break;
    }
    case GLTF_PATH_SCALE:
      node->scale[0] = lerp(v0[0], v1[0], factor);
      node->scale[1] = lerp(v0[1], v1[1], factor);
      node->scale[2] = lerp(v0[2], v1[2], factor);
      break;
    case GLTF_PATH_WEIGHTS:
      /* TODO: morph target weights */
      break;
    }
  }
  apply_global_anim_correction(model, anim);
  if (anim->floor_node >= 0 && anim->floor_node < model->node_count) {
    GltfNode *hips = &model->nodes[anim->floor_node];
    for (int k = 0; k < 3; k++) hips->translation[k] += anim->floor_shift[k];
  }
}

/* Estimate a single floor for the clip. Measuring the lower ankle preserves
 * differences in knee bend and lets the other foot lift freely. */
static void measure_floor(GltfModel *pose, GltfAnimation *clip, const FootLock *lock) {
  const float length = fminf(lock->feet[0].length, lock->feet[1].length);
  if (length <= 1e-5f || lock->pelvis < 0 || lock->pelvis >= pose->node_count ||
      pose->nodes[lock->pelvis].is_spring_bone || !isfinite(clip->duration) ||
      clip->duration <= 0) return;

  /* A constant local displacement requires a fixed parent transform. */
  int p = pose->nodes[lock->pelvis].parent_index;
  for (int depth = 0; p >= 0; depth++, p = pose->nodes[p].parent_index) {
    if (depth >= pose->node_count || p >= pose->node_count || pose->nodes[p].is_spring_bone ||
        (p < clip->node_mask_count && clip->node_mask && clip->node_mask[p])) return;
  }
  enum { samples = 21 };
  float heights[samples], endpoints[2];
  int count = 0;
  for (int i = 0; i < samples; i++) {
    sample_animation(pose, clip, clip->duration * i / (samples - 1));
    gltf_update_transforms(pose);
    float lowest = INFINITY;
    for (int side = 0; side < 2; side++) {
      const FootPlant *foot = &lock->feet[side];
      float ankle = pose->nodes[foot->ankle].world_matrix[13];
      float hip = pose->nodes[foot->hip].world_matrix[13];
      if (hip - ankle >= 0.8f * foot->length)
        lowest = fminf(lowest, ankle - foot->ground_height);
    }
    if (i == 0) endpoints[0] = lowest;
    if (i == samples-1) endpoints[1] = lowest;
    if (fabsf(lowest) > 0.10f * length) continue;
    int j = count++;
    while (j > 0 && heights[j - 1] > lowest) {
      heights[j] = heights[j - 1];
      j--;
    }
    heights[j] = lowest;
  }
  /* Ignore isolated touchdowns and clips without a consistent support level. */
  if (count <= samples / 2 || heights[3*count/4] - heights[count/4] > 0.04f * length)
    return;
  float height = 0.5f * (heights[count/2] + heights[(count-1)/2]);
  // Favor the poses used at clip switches when they agree with the
  // measured floor. An airborne first or last frame gets no vote.
  float sum = height;
  int votes = 1;
  for (int i = 0; i < 2; i++) {
    if (fabsf(endpoints[i] - height) < 0.04f * length && fabsf(endpoints[i]) <= 0.10f * length) {
      sum += endpoints[i];
      votes++;
    }
  }
  height = sum / votes;
  if (fabsf(height) > 0.002f * length &&
      foot_lock_pelvis_delta(lock, pose, -height, clip->floor_shift))
    clip->floor_node = lock->pelvis;
}

static void prepare_floor_alignment(Animator *anim) {
  if (!anim || !anim->model) return;
  /* Sample on a private pose so a reload cannot disturb the outgoing pose,
   * its spring state, or the pre-IK snapshot used by the next transition. */
  GltfModel pose = *anim->model;
  pose.nodes = NULL;
  for (int i = 0; i < pose.animation_count; i++) {
    GltfAnimation *clip = &pose.animations[i];
    clip->floor_node = -1;
    if (!clip->align_floor || !anim->foot_lock.clip_allowed || pose.node_count <= 0) continue;
    if (!pose.nodes) {
      size_t bytes = (size_t)pose.node_count * sizeof(GltfNode);
      pose.nodes = malloc(bytes);
      if (!pose.nodes) continue;
      memcpy(pose.nodes, anim->model->nodes, bytes);
    }
    measure_floor(&pose, clip, &anim->foot_lock);
  }
  free(pose.nodes);
}

void animator_set_floor_contact(Animator *anim, bool allowed) {
  if (anim->foot_lock.clip_allowed == allowed) return;
  anim->foot_lock.clip_allowed = allowed;
  foot_lock_new_clip(&anim->foot_lock);
  prepare_floor_alignment(anim);
}

static void copy_pose_arrays(GltfModel *model, float *t, float *r, float *s) {
  int n = model->node_count;
  for (int i = 0; i < n; i++) {
    GltfNode *node = &model->nodes[i];
    memcpy(&t[i * 3], node->translation, 3 * sizeof(float));
    memcpy(&r[i * 4], node->rotation, 4 * sizeof(float));
    memcpy(&s[i * 3], node->scale, 3 * sizeof(float));
  }
}

static void restore_pose_arrays(GltfModel *model, const float *t,
                                const float *r, const float *s) {
  int n = model->node_count;
  for (int i = 0; i < n; i++) {
    GltfNode *node = &model->nodes[i];
    memcpy(node->translation, &t[i * 3], 3 * sizeof(float));
    memcpy(node->rotation, &r[i * 4], 4 * sizeof(float));
    memcpy(node->scale, &s[i * 3], 3 * sizeof(float));
  }
}

static bool animation_is_loopable(Animator *anim, int anim_idx) {
  if (!anim || !anim->model)
    return false;
  if (anim_idx < 0 || anim_idx >= anim->model->animation_count)
    return false;

  GltfModel *model = anim->model;
  GltfAnimation *animation = &model->animations[anim_idx];
  if (animation->duration <= 0.0f)
    return false;

  int n = model->node_count;
  float *saved_t = malloc((size_t)n * 3 * sizeof(float));
  float *saved_r = malloc((size_t)n * 4 * sizeof(float));
  float *saved_s = malloc((size_t)n * 3 * sizeof(float));
  float *start_t = malloc((size_t)n * 3 * sizeof(float));
  float *start_r = malloc((size_t)n * 4 * sizeof(float));
  float *start_s = malloc((size_t)n * 3 * sizeof(float));
  float *end_t = malloc((size_t)n * 3 * sizeof(float));
  float *end_r = malloc((size_t)n * 4 * sizeof(float));
  float *end_s = malloc((size_t)n * 3 * sizeof(float));

  if (!saved_t || !saved_r || !saved_s || !start_t || !start_r || !start_s ||
      !end_t || !end_r || !end_s) {
    free(saved_t);
    free(saved_r);
    free(saved_s);
    free(start_t);
    free(start_r);
    free(start_s);
    free(end_t);
    free(end_r);
    free(end_s);
    return false;
  }

  copy_pose_arrays(model, saved_t, saved_r, saved_s);

  sample_animation(model, animation, 0.0f);
  copy_pose_arrays(model, start_t, start_r, start_s);
  sample_animation(model, animation, animation->duration);
  copy_pose_arrays(model, end_t, end_r, end_s);

  restore_pose_arrays(model, saved_t, saved_r, saved_s);
  gltf_update_transforms(model);

  free(saved_t);
  free(saved_r);
  free(saved_s);

  const float pos_eps = 5e-3f;
  const float pos_eps_sq = pos_eps * pos_eps;
  const float scale_eps = 5e-3f;
  const float rot_angle = 0.2f;
  const float rot_dot_min = cosf(rot_angle * 0.5f);

  bool loopable = true;
  for (int i = 0; i < n; i++) {
    GltfNode *node = &model->nodes[i];
    if (node->is_spring_bone)
      continue;
    uint8_t mask = (animation->node_mask && i < animation->node_mask_count)
                       ? animation->node_mask[i]
                       : 0;
    if (mask == 0)
      continue;

    if (mask & 1) {
      float dx = start_t[i * 3 + 0] - end_t[i * 3 + 0];
      float dy = start_t[i * 3 + 1] - end_t[i * 3 + 1];
      float dz = start_t[i * 3 + 2] - end_t[i * 3 + 2];
      float d2 = dx * dx + dy * dy + dz * dz;
      if (d2 > pos_eps_sq) {
        // printf("Loop check fail: anim=%s node=%s idx=%d translation
        // delta=(%.4f, %.4f, %.4f)\n",
        //        animation->name, node->name, i, dx, dy, dz);
        loopable = false;
        break;
      }
    }
    if (mask & 2) {
      float dot = start_r[i * 4 + 0] * end_r[i * 4 + 0] +
                  start_r[i * 4 + 1] * end_r[i * 4 + 1] +
                  start_r[i * 4 + 2] * end_r[i * 4 + 2] +
                  start_r[i * 4 + 3] * end_r[i * 4 + 3];
      if (dot < 0.0f)
        dot = -dot;
      if (dot < rot_dot_min) {
        // printf("Loop check fail: anim=%s node=%s idx=%d rotation dot=%.4f\n",
        //        animation->name, node->name, i, dot);
        loopable = false;
        break;
      }
    }
    if (mask & 4) {
      float dx = start_s[i * 3 + 0] - end_s[i * 3 + 0];
      float dy = start_s[i * 3 + 1] - end_s[i * 3 + 1];
      float dz = start_s[i * 3 + 2] - end_s[i * 3 + 2];
      if (fabsf(dx) > scale_eps || fabsf(dy) > scale_eps ||
          fabsf(dz) > scale_eps) {
        // printf("Loop check fail: anim=%s node=%s idx=%d scale delta=(%.4f,
        // %.4f, %.4f)\n",
        //        animation->name, node->name, i, dx, dy, dz);
        loopable = false;
        break;
      }
    }
  }

  free(start_t);
  free(start_r);
  free(start_s);
  free(end_t);
  free(end_r);
  free(end_s);
  return loopable;
}

void animator_update(Animator *anim, float dt) {
  if (!anim->model || !anim->playing)
    return;
  if (anim->current_animation < 0 ||
      anim->current_animation >= anim->model->animation_count)
    return;

  GltfModel *model = anim->model;

  /* Normal playback */
  GltfAnimation *animation = &model->animations[anim->current_animation];
  const float dt_scaled = dt * anim->speed;
  anim->time += dt_scaled;

  bool wrapped = false;
  if (animation->duration > 0) {
    while (anim->time > animation->duration || anim->time < 0) {
      if (anim->loop_remaining == 0) {
        anim->time = anim->time < 0 ? 0 : animation->duration;
        break;
      }
      anim->time += anim->time < 0 ? animation->duration : -animation->duration;
      if (anim->loop_remaining > 0) anim->loop_remaining--;
      wrapped = true;
    }
  }
  if (wrapped) {
    foot_lock_reset_reference(&anim->foot_lock);
#ifdef VRM_USE_OZZ
    if (g_ozz_ready && g_ozz_enabled)
      ozz_bridge_begin_loop(anim->current_animation, animation->duration,
                            anim->speed, g_anim_seam_blend_time_default,
                            anim->current_animation_loopable);
#endif
  }

  /* Observe contacts on the raw target, so the fade itself is never mistaken
   * for a walking step. IK then constrains the fully blended display pose. */
#ifdef VRM_USE_OZZ
  if (!(g_ozz_ready && g_ozz_enabled) ||
      !ozz_bridge_sample_into_model(model, anim->current_animation, anim->time)) {
    sample_animation(model, animation, anim->time);
  } else {
    ozz_bridge_align_loop(model, anim->time, dt, wrapped);
  }
#else
  sample_animation(model, animation, anim->time);
#endif
  gltf_update_transforms(model);
  foot_lock_observe(&anim->foot_lock, model, dt);
#ifdef VRM_USE_OZZ
  if (g_ozz_ready && g_ozz_enabled && ozz_bridge_blend_apply(model, dt))
    gltf_update_transforms(model);

  /* Transitions operate upstream of IK. Recording the corrected pose here
   * would apply the existing pelvis/leg correction a second time on restart. */
  if (g_ozz_ready && g_ozz_enabled) ozz_bridge_record_pose(model, dt);
#endif
  foot_lock_apply(&anim->foot_lock, model, dt);
  palm_contact_apply(model);
}

void animator_play(Animator *anim, float speed) {
  anim->playing = true;
  anim->speed = speed;
}

void animator_pause(Animator *anim) {
  anim->playing = false;
#ifdef VRM_USE_OZZ
  ozz_bridge_reset_velocity();
#endif
}

void animator_set_time(Animator *anim, float t) {
  foot_lock_reset(&anim->foot_lock);
#ifdef VRM_USE_OZZ
  ozz_bridge_blend_cancel();
  ozz_bridge_snapshot_invalidate();
#endif
  anim->time = t;
  if (anim->model && anim->current_animation >= 0) {
    GltfAnimation *animation =
        &anim->model->animations[anim->current_animation];
#ifdef VRM_USE_OZZ
    if (g_ozz_ready && g_ozz_enabled) {
      if (!ozz_bridge_sample_into_model(anim->model, anim->current_animation,
                                        anim->time)) {
        sample_animation(anim->model, animation, anim->time);
      }
    } else {
      sample_animation(anim->model, animation, anim->time);
    }
#else
    sample_animation(anim->model, animation, anim->time);
#endif
    gltf_update_transforms(anim->model);
#ifdef VRM_USE_OZZ
    if (g_ozz_ready && g_ozz_enabled) ozz_bridge_record_pose(anim->model, 0);
#endif
    palm_contact_apply(anim->model);
  }
}

void animator_set_animation(Animator *anim, int index) {
  if (!anim->model)
    return;
  if (index >= 0 && index < anim->model->animation_count) {
    foot_lock_reset(&anim->foot_lock);
    foot_lock_new_clip(&anim->foot_lock);
#ifdef VRM_USE_OZZ
    ozz_bridge_blend_cancel();
    ozz_bridge_snapshot_invalidate();
#endif
    anim->current_animation = index;
    anim->time = 0;
    anim->current_animation_loopable = animation_is_loopable(anim, index);
    anim->loop_remaining = animator_compute_loop_remaining(anim, index);
    GltfAnimation *animation =
        &anim->model->animations[anim->current_animation];
#ifdef VRM_USE_OZZ
    if (g_ozz_ready && g_ozz_enabled) {
      if (!ozz_bridge_sample_into_model(anim->model, anim->current_animation,
                                        anim->time)) {
        sample_animation(anim->model, animation, anim->time);
      }
    } else {
      sample_animation(anim->model, animation, anim->time);
    }
#else
    sample_animation(anim->model, animation, anim->time);
#endif
    gltf_update_transforms(anim->model);
#ifdef VRM_USE_OZZ
    if (g_ozz_ready && g_ozz_enabled) ozz_bridge_record_pose(anim->model, 0);
#endif
    palm_contact_apply(anim->model);
  }
}

/* Compute quaternion angular distance in radians */
static float quat_angle_distance(const float *q1, const float *q2) {
  float dot = q1[0] * q2[0] + q1[1] * q2[1] + q1[2] * q2[2] + q1[3] * q2[3];
  if (dot < 0.0f)
    dot = -dot; /* Handle quaternion double-cover */
  if (dot > 1.0f)
    dot = 1.0f;
  return 2.0f * acosf(dot);
}

/* Compute blend time based on pose difference */
float animator_compute_auto_blend_time(Animator *anim, int to_anim) {
  if (!anim || !anim->model)
    return g_anim_blend_time_default;
  GltfModel *model = anim->model;
  if (to_anim < 0 || to_anim >= model->animation_count)
    return g_anim_blend_time_default;

  int n = model->node_count;
  if (n <= 0)
    return g_anim_blend_time_default;

  /* Save current pose */
  float *saved_t = malloc((size_t)n * 3 * sizeof(float));
  float *saved_r = malloc((size_t)n * 4 * sizeof(float));
  float *saved_s = malloc((size_t)n * 3 * sizeof(float));
  if (!saved_t || !saved_r || !saved_s) {
    free(saved_t);
    free(saved_r);
    free(saved_s);
    return g_anim_blend_time_default;
  }
  copy_pose_arrays(model, saved_t, saved_r, saved_s);

  /* Sample target animation at t=0 */
  GltfAnimation *target = &model->animations[to_anim];
  sample_animation(model, target, 0.0f);

  /* Find max pose distance (translation/rotation/scale) */
  const float rot_weight = 0.5f;
  const float scale_weight = 0.5f;
  float max_dist = 0.0f;
  for (int i = 0; i < n; i++) {
    GltfNode *node = &model->nodes[i];
    uint8_t mask =
        target->node_mask
            ? ((i < target->node_mask_count) ? target->node_mask[i] : 0)
            : 7;
    if (mask == 0)
      continue;

    float trans_dist = 0.0f;
    float rot_dist = 0.0f;
    float scale_dist = 0.0f;

    if (mask & 1) {
      float dx = saved_t[i * 3 + 0] - node->translation[0];
      float dy = saved_t[i * 3 + 1] - node->translation[1];
      float dz = saved_t[i * 3 + 2] - node->translation[2];
      trans_dist = sqrtf(dx * dx + dy * dy + dz * dz);
    }
    if (mask & 2) {
      rot_dist = quat_angle_distance(&saved_r[i * 4], node->rotation);
    }
    if (mask & 4) {
      float sx = fabsf(saved_s[i * 3 + 0] - node->scale[0]);
      float sy = fabsf(saved_s[i * 3 + 1] - node->scale[1]);
      float sz = fabsf(saved_s[i * 3 + 2] - node->scale[2]);
      scale_dist = fmaxf(sx, fmaxf(sy, sz));
    }

    float dist = fmaxf(trans_dist,
                       fmaxf(rot_dist * rot_weight, scale_dist * scale_weight));
    if (dist > max_dist)
      max_dist = dist;
  }

  /* Restore original pose */
  restore_pose_arrays(model, saved_t, saved_r, saved_s);
  gltf_update_transforms(model);
  free(saved_t);
  free(saved_r);
  free(saved_s);

  /* Map distance to blend time */
  float blend_time = max_dist * 0.45f;
  if (blend_time < 0.2f)
    blend_time = 0.2f;
  if (blend_time > 0.8f)
    blend_time = 0.8f;

  // printf("Auto blend time: max_dist=%.3f -> %.2fs\n", max_dist, blend_time);

  return blend_time;
}

void animator_blend_to(Animator *anim, int index, float duration,
                       int loop_remaining) {
  if (!anim->model)
    return;
  if (index < 0 || index >= anim->model->animation_count)
    return;
  if (anim->loop_policy_set && !anim->loop_allowed) loop_remaining = 0;

#ifdef VRM_USE_OZZ
  if (g_ozz_ready && g_ozz_enabled && duration > 0.001f) {
    const int from_index = anim->current_animation;
    const float from_time = anim->time;
    foot_lock_new_clip(&anim->foot_lock);
    const float to_time = 0.0f; /* Preserve the beginning of authored actions. */

    // Prefer blending from a pre-captured snapshot (used across animation
    // loads, when the source clip may no longer exist).
    if (ozz_bridge_blend_from_snapshot(index, to_time, duration, anim->speed)) {
      anim->current_animation = index;
      anim->time = to_time;
      anim->loop_remaining = loop_remaining;
      anim->current_animation_loopable = animation_is_loopable(anim, index);
      return;
    }

    // Otherwise blend directly from the currently playing clip/time.
    if (from_index >= 0 && from_index < anim->model->animation_count) {
      ozz_bridge_blend_start(from_index, from_time, index, to_time, duration, anim->speed);
      anim->current_animation = index;
      anim->time = to_time;
      anim->loop_remaining = loop_remaining;
      anim->current_animation_loopable = animation_is_loopable(anim, index);
      return;
    }
  }
#endif

  // Fallback: immediate switch (legacy or no ozz)
  animator_set_animation(anim, index);
  anim->loop_remaining = loop_remaining;
}

int animator_compute_loop_remaining(Animator *anim, int index) {
  if (anim->loop_policy_set) return anim->loop_allowed ? -1 : 0;
  return animation_is_loopable(anim, index) ? -1 : 0;
}

void animator_set_loop_policy(Animator *anim, bool specified, bool allowed) {
  anim->loop_policy_set = specified;
  anim->loop_allowed = allowed;
  if (specified && !allowed) anim->loop_remaining = 0;
}

void animator_sample_frame(GltfModel *model, int anim_idx, float time) {
  if (!model || anim_idx < 0 || anim_idx >= model->animation_count)
    return;
#ifdef VRM_USE_OZZ
  if (!(g_ozz_ready && g_ozz_enabled) ||
      !ozz_bridge_sample_into_model(model, anim_idx, time)) {
    sample_animation(model, &model->animations[anim_idx], time);
  }
#else
  sample_animation(model, &model->animations[anim_idx], time);
#endif
  if (model->palm_contacts) {
    gltf_update_transforms(model);
    palm_contact_apply(model);
  }
}

void animator_set_use_ozz(Animator *anim, bool enabled) {
#ifdef VRM_USE_OZZ
  g_ozz_enabled = enabled;
  if (enabled) {
    g_ozz_ready = ozz_bridge_set_model(anim ? anim->model : NULL);
  } else {
    g_ozz_ready = false;
    ozz_bridge_clear_model();
  }
#else
  (void)anim;
  (void)enabled;
#endif
}

bool animator_get_use_ozz(const Animator *anim) {
  (void)anim;
#ifdef VRM_USE_OZZ
  return g_ozz_enabled;
#else
  return false;
#endif
}

void animator_rebuild_ozz(Animator *anim, bool keep_snapshot) {
  prepare_floor_alignment(anim);
  (void)keep_snapshot;
#ifdef VRM_USE_OZZ
  if (!g_ozz_enabled) {
    g_ozz_ready = false;
    return;
  }
  if (!keep_snapshot) {
    ozz_bridge_snapshot_invalidate();
  }
  g_ozz_ready = ozz_bridge_set_model(anim ? anim->model : NULL);
#endif
}
