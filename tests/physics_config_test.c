#define _XOPEN_SOURCE 700
#include "physics_config.h"
#include "../deps/cjson/cJSON.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void write_text(const char *path, const char *text) {
    FILE *f=fopen(path,"w");assert(f);fputs(text,f);assert(fclose(f)==0);
}
static char *read_text(const char *path) {
    FILE *f=fopen(path,"r");assert(f);assert(fseek(f,0,SEEK_END)==0);long size=ftell(f);rewind(f);
    char *text=calloc((size_t)size+1,1);assert(text);assert(fread(text,1,(size_t)size,f)==(size_t)size);fclose(f);return text;
}
int main(void) {
    char directory[]="/tmp/vrm-physics-config-XXXXXX";assert(mkdtemp(directory));
    char settings[512],profiles[530],first[512],second[512],alias[512];
    snprintf(settings,sizeof(settings),"%s/renderer.cfg",directory);
    snprintf(profiles,sizeof(profiles),"%s.physics.json",settings);
    snprintf(first,sizeof(first),"%s/one.vrm",directory);write_text(first,"first source");
    snprintf(second,sizeof(second),"%s/two.vrm",directory);write_text(second,"second source");
    snprintf(alias,sizeof(alias),"%s/alias.vrm",directory);assert(symlink(first,alias)==0);
    PhysicsConfig a,b,loaded;
    assert(physics_config_load(settings,first,&a));
    assert(a.gravity==1 && a.cloth_gravity==1 && a.stiffness==1 && a.garment_collisions);
    assert(access(profiles,F_OK)!=0);
    assert(physics_config_reset(settings,first));assert(access(profiles,F_OK)!=0);
    a.stiffness=2;a.drag=.75f;a.gravity=.25f;a.cloth_mode=true;a.garment_collisions=false;
    a.cloth_stiffness=.5f;a.cloth_drag=2;a.cloth_gravity=.8f;a.cloth_taper=.2f;
    assert(physics_config_save(settings,first,&a));
    struct stat info;assert(stat(profiles,&info)==0 && (info.st_mode&0777)==0600);
    assert(physics_config_load(settings,alias,&loaded));
    assert(loaded.stiffness==2 && loaded.cloth_mode && !loaded.garment_collisions && loaded.cloth_drag==2);
    physics_config_defaults(&b);b.stiffness=3;
    assert(physics_config_save(settings,second,&b));
    assert(physics_config_load(settings,first,&loaded));assert(loaded.stiffness==2);
    assert(physics_config_reset(settings,alias));
    assert(physics_config_load(settings,first,&loaded));assert(loaded.stiffness==1 && !loaded.cloth_mode && loaded.garment_collisions);
    assert(physics_config_load(settings,second,&loaded));assert(loaded.stiffness==3);
    char *before=read_text(profiles);
    a.gravity=NAN;assert(!physics_config_save(settings,first,&a));
    char *after=read_text(profiles);assert(strcmp(before,after)==0);free(after);
    a.gravity=7;assert(!physics_config_save(settings,first,&a));
    cJSON *root=cJSON_Parse(before);free(before);assert(root);
    cJSON_AddStringToObject(root,"future_root","keep");
    cJSON *profile=cJSON_GetObjectItemCaseSensitive(cJSON_GetObjectItemCaseSensitive(root,"models"),second);
    cJSON_AddStringToObject(profile,"future_parameter","keep");
    char *json=cJSON_PrintUnformatted(root);write_text(profiles,json);free(json);cJSON_Delete(root);
    assert(physics_config_save(settings,second,&b));
    assert(physics_config_reset(settings,second));
    json=read_text(profiles);assert(strstr(json,"future_root") && strstr(json,"future_parameter"));free(json);
    assert(physics_config_load(settings,second,&loaded));assert(loaded.stiffness==1);
    /* Malformed and future documents are never silently overwritten. */
    const char *bad[]={"{broken", "{\"version\":2,\"models\":{}}", "[]"};
    for(unsigned i=0;i<sizeof(bad)/sizeof(bad[0]);i++) {
        write_text(profiles,bad[i]);
        assert(!physics_config_load(settings,first,&loaded));assert(loaded.stiffness==1);
        assert(!physics_config_save(settings,second,&b));assert(!physics_config_reset(settings,first));
        json=read_text(profiles);assert(strcmp(json,bad[i])==0);free(json);
    }
    write_text(profiles,"{\"version\":1,\"models\":{}}");
    assert(!physics_config_save("/dev/null/renderer.cfg",first,&b));
    /* Settings and source models are never rewritten. */
    assert(access(settings,F_OK)!=0);
    json=read_text(first);assert(strcmp(json,"first source")==0);free(json);
    unlink(profiles);unlink(alias);unlink(first);unlink(second);rmdir(directory);
    puts("Physics profiles: model isolation, canonical paths, defaults/reset, atomic validation and future fields passed");
}
