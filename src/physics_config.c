#define _XOPEN_SOURCE 700
#include "physics_config.h"
#include "spring_bones.h"
#include "../deps/cjson/cJSON.h"
#include <errno.h>
#include <limits.h>
#include <math.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define PROFILE_LIMIT (4 * 1024 * 1024)
static const struct { const char *key; size_t offset; float maximum; } fields[] = {
    {"stiffness", offsetof(PhysicsConfig, stiffness), 5},
    {"drag", offsetof(PhysicsConfig, drag), 3},
    {"gravity", offsetof(PhysicsConfig, gravity), 5},
    {"cloth_stiffness", offsetof(PhysicsConfig, cloth_stiffness), 3},
    {"cloth_drag", offsetof(PhysicsConfig, cloth_drag), 3},
    {"cloth_gravity", offsetof(PhysicsConfig, cloth_gravity), 3},
    {"cloth_taper", offsetof(PhysicsConfig, cloth_taper), 1},
};

void physics_config_defaults(PhysicsConfig *c) {
    *c = (PhysicsConfig){SPRING_DEFAULT_STIFFNESS, SPRING_DEFAULT_DRAG, SPRING_DEFAULT_GRAVITY,
        SPRING_DEFAULT_CLOTH_STIFFNESS, SPRING_DEFAULT_CLOTH_DRAG, SPRING_DEFAULT_CLOTH_GRAVITY,
        SPRING_DEFAULT_CLOTH_TAPER, SPRING_DEFAULT_CLOTH_MODE, SPRING_DEFAULT_GARMENT_COLLISIONS};
}

static char *model_key(const char *model) {
    if (!model || !*model) return NULL;
    char *resolved = realpath(model, NULL);
    if (resolved) return resolved;
    /* An already loaded source may have been removed; absolute paths still
       identify its saved profile for reset without modifying the source. */
    return model[0] == '/' ? strdup(model) : NULL;
}

static bool profile_path(const char *settings, char path[PATH_MAX]) {
    if (!settings || !*settings) return false;
    int n = snprintf(path, PATH_MAX, "%s.physics.json", settings);
    return n > 0 && n < PATH_MAX;
}

static cJSON *document(const char *path, bool *missing) {
    *missing = false;
    FILE *f = fopen(path, "rb");
    if (!f) {
        if (errno != ENOENT) return NULL;
        *missing = true;
        cJSON *root = cJSON_CreateObject();
        cJSON_AddNumberToObject(root, "version", 1);
        cJSON_AddObjectToObject(root, "models");
        return root;
    }
    char *text = malloc(PROFILE_LIMIT + 1);
    if (!text) { fclose(f); return NULL; }
    size_t size = fread(text, 1, PROFILE_LIMIT + 1, f);
    bool ok = !ferror(f) && size <= PROFILE_LIMIT;
    if (fclose(f) != 0) ok = false;
    cJSON *root = NULL;
    if (ok) {
        text[size] = 0;
        root = cJSON_ParseWithOpts(text, NULL, true);
    }
    free(text);
    if (!root) return NULL;
    cJSON *version = cJSON_GetObjectItemCaseSensitive(root, "version");
    if (!cJSON_IsObject(root) || !cJSON_IsNumber(version) || version->valuedouble != 1 ||
        !cJSON_IsObject(cJSON_GetObjectItemCaseSensitive(root, "models"))) {
        cJSON_Delete(root); return NULL;
    }
    return root;
}

static bool decode(cJSON *profile, PhysicsConfig *c) {
    PhysicsConfig values = *c;
    if (!cJSON_IsObject(profile)) return false;
    for (size_t i = 0; i < sizeof(fields)/sizeof(fields[0]); i++) {
        cJSON *v = cJSON_GetObjectItemCaseSensitive(profile, fields[i].key);
        if (!v) continue;
        if (!cJSON_IsNumber(v) || !isfinite(v->valuedouble) || v->valuedouble < 0 || v->valuedouble > fields[i].maximum) return false;
        *(float *)((char *)&values + fields[i].offset) = (float)v->valuedouble;
    }
    cJSON *cloth = cJSON_GetObjectItemCaseSensitive(profile, "cloth_mode");
    cJSON *garment = cJSON_GetObjectItemCaseSensitive(profile, "garment_collisions");
    if ((cloth && !cJSON_IsBool(cloth)) || (garment && !cJSON_IsBool(garment))) return false;
    if (cloth) values.cloth_mode = cJSON_IsTrue(cloth);
    if (garment) values.garment_collisions = cJSON_IsTrue(garment);
    *c = values;
    return true;
}

bool physics_config_load(const char *settings, const char *model, PhysicsConfig *c) {
    if (!c) return false;
    physics_config_defaults(c);
    char path[PATH_MAX];
    if (!profile_path(settings, path)) return false;
    char *key = model_key(model);
    if (!key) return false;
    bool missing;
    cJSON *root = document(path, &missing);
    bool ok = root != NULL;
    cJSON *profile = cJSON_GetObjectItemCaseSensitive(cJSON_GetObjectItemCaseSensitive(root, "models"), key);
    if (profile) ok = decode(profile, c);
    cJSON_Delete(root); free(key);
    return ok;
}

static bool write_document(const char *path, cJSON *root) {
    char temporary[PATH_MAX];
    int length = snprintf(temporary, sizeof(temporary), "%s.tmp.XXXXXX", path);
    if (length < 0 || length >= (int)sizeof(temporary)) return false;
    char *text = cJSON_PrintUnformatted(root);
    if (!text) return false;
    size_t size = strlen(text);
    if (size > PROFILE_LIMIT) { free(text); return false; }
    int fd = mkstemp(temporary);
    if (fd < 0) { free(text); return false; }
    FILE *f = fdopen(fd, "w");
    if (!f) { free(text); close(fd); unlink(temporary); return false; }
    bool ok = fwrite(text, 1, size, f) == size;
    free(text);
    if (fflush(f) != 0 || fsync(fd) != 0) ok = false;
    if (fclose(f) != 0) ok = false;
    if (ok && rename(temporary, path) == 0) return true;
    unlink(temporary);
    return false;
}

static bool update(const char *settings, const char *model, const PhysicsConfig *config) {
    char path[PATH_MAX];
    if (!profile_path(settings, path)) return false;
    char *key = model_key(model);
    if (!key) return false;
    bool missing;
    cJSON *root = document(path, &missing);
    if (!root) { free(key); return false; }
    cJSON *models = cJSON_GetObjectItemCaseSensitive(root, "models");
    cJSON *profile = cJSON_GetObjectItemCaseSensitive(models, key);
    bool ok = true;
    if (profile && !cJSON_IsObject(profile)) ok = false;
    if (ok && !profile && config) profile = cJSON_AddObjectToObject(models, key);
    if (ok && profile) {
        for (size_t i = 0; i < sizeof(fields)/sizeof(fields[0]); i++) {
            float value = config ? *(const float *)((const char *)config + fields[i].offset) : 0;
            if (config && (!isfinite(value) || value < 0 || value > fields[i].maximum)) { ok = false; break; }
            cJSON_DeleteItemFromObjectCaseSensitive(profile, fields[i].key);
            if (config) cJSON_AddNumberToObject(profile, fields[i].key, value);
        }
        cJSON_DeleteItemFromObjectCaseSensitive(profile, "cloth_mode");
        cJSON_DeleteItemFromObjectCaseSensitive(profile, "garment_collisions");
        if (config) {
            cJSON_AddBoolToObject(profile, "cloth_mode", config->cloth_mode);
            cJSON_AddBoolToObject(profile, "garment_collisions", config->garment_collisions);
        } else if (!cJSON_GetArraySize(profile)) cJSON_DeleteItemFromObjectCaseSensitive(models, key);
    }
    if (ok && !(missing && !config)) ok = write_document(path, root);
    cJSON_Delete(root); free(key);
    return ok;
}

bool physics_config_save(const char *settings, const char *model, const PhysicsConfig *config) {
    return config && update(settings, model, config);
}

bool physics_config_reset(const char *settings, const char *model) {
    return update(settings, model, NULL);
}
