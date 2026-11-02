#ifndef PHYSICS_CONFIG_H
#define PHYSICS_CONFIG_H
#include <stdbool.h>

typedef struct {
    float stiffness, drag, gravity;
    float cloth_stiffness, cloth_drag, cloth_gravity, cloth_taper;
    bool cloth_mode, garment_collisions;
} PhysicsConfig;

void physics_config_defaults(PhysicsConfig *config);
/* Profiles live in <renderer settings path>.physics.json, keyed by canonical
   model path. Missing profiles load defaults. Invalid files fail without writes. */
bool physics_config_load(const char *settings_path, const char *model_path, PhysicsConfig *config);
bool physics_config_save(const char *settings_path, const char *model_path, const PhysicsConfig *config);
bool physics_config_reset(const char *settings_path, const char *model_path);
#endif
