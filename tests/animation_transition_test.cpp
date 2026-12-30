/* Real ozz sampling + Animator orchestration with a synthetic rig; no GL context. */
extern "C" {
#include "animator.h"
}
#include "ozz_bridge.h"
#include <cassert>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <initializer_list>

static void floor_alignment(Animator &anim, GltfModel &model, int fps) {
    // Same stance from two different rigs, one with a brief jump and dip.
    const float ground=model.nodes[0].base_translation[1];
    float times[]={0,1,1.25f,1.5f,2,2.25f,2.5f,4};
    float motion[]={0,0.98f,0, 0,0.98f,0, 0,1.28f,0, 0,0.98f,0,
                    0,0.98f,0, 0,0.78f,0, 0,0.98f,0, 0,0.98f,0};
    float high[]={0,1.05f,0, 0,1.05f,0};
    float air[]={0,1.40f,0, 0,1.40f,0};
    GltfAnimation *original=model.animations;
    GltfAnimation clips[]={*original,*original,*original};
    GltfAnimSampler tracks[]={*original->samplers,*original->samplers,*original->samplers};
    tracks[0].input=times;tracks[0].keyframe_count=8;tracks[0].output=motion;
    tracks[1].output=high;tracks[2].output=air;
    for(int i=0;i<3;i++) {
        clips[i].align_floor=true;
        clips[i].samplers=&tracks[i];
    }
    model.animations=clips;model.animation_count=3;
    float &y=model.nodes[0].translation[1];
    anim.foot_lock.enabled=false;
    animator_set_model(&anim,&model);
    for(bool ozz:{false,true}) {
        animator_set_use_ozz(&anim,ozz);
        animator_set_animation(&anim,0);
        assert(std::fabs(y-ground)<0.001f);
        animator_set_time(&anim,1.25f);
        assert(std::fabs(y-ground-0.30f)<0.001f);
        animator_set_time(&anim,2.25f);
        assert(std::fabs(y-ground+0.20f)<0.001f);
        animator_sample_frame(&model,2,0);
        assert(std::fabs(y-1.40f)<0.001f);
        animator_sample_frame(&model,1,0);
        assert(std::fabs(y-ground)<0.001f);
        animator_set_floor_contact(&anim,false);
        animator_set_time(&anim,0);
        assert(std::fabs(y-0.98f)<0.001f);
        animator_set_floor_contact(&anim,true);
        assert(!anim.foot_lock.enabled);
        animator_set_time(&anim,0);
        assert(std::fabs(y-ground)<0.001f);
    }
    animator_play(&anim,1);
    animator_blend_to(&anim,1,0.45f,0);
    for(int frame=0;frame<fps;frame++) {
        animator_update(&anim,1.0f/fps);
        assert(std::fabs(y-ground)<0.001f);
    }
    // Reload with a snapshot and planted feet. Calibration must neither
    // move the outgoing pose nor accumulate changes in the source data.
    anim.foot_lock.enabled=true;
    animator_set_animation(&anim,1);
    for(int frame=0;frame<fps;frame++) animator_update(&anim,1.0f/fps);
    const float planted=y;
    ozz_bridge_snapshot_pose(&model,1,anim.time);
    animator_set_model(&anim,&model);
    assert(y==planted && ozz_bridge_snapshot_available());
    animator_blend_to(&anim,0,0.45f,0);
    for(int frame=0;frame<fps/2;frame++) {
        animator_update(&anim,1.0f/fps);
        assert(std::fabs(y-planted)<0.001f);
        assert(anim.foot_lock.feet[0].planted && anim.foot_lock.feet[1].planted);
    }
    assert(motion[1]==0.98f && high[1]==1.05f);
    model.animations=original;model.animation_count=1;
}

static void foot_transition_continuity(int fps) {
    GltfModel model{};GltfNode nodes[7]{};GltfSkin skin{};
    int children[7][2]{},parents[]={-1,0,1,2,0,4,5},joints[]={0,1,2,3,4,5,6},root=0;
    char names[7][32]={"hips","leftUpperLeg","leftLowerLeg","leftFoot",
                       "rightUpperLeg","rightLowerLeg","rightFoot"};
    for(int i=0;i<7;i++) {
        auto &node=nodes[i];node.parent_index=parents[i];node.children=children[i];
        node.rotation[3]=node.base_rotation[3]=1;
        for(int k=0;k<3;k++)node.scale[k]=node.base_scale[k]=1;
        if(parents[i]>=0)nodes[parents[i]].children[nodes[parents[i]].child_count++]=i;
    }
    nodes[0].translation[1]=nodes[0].base_translation[1]=1.02f;
    nodes[1].translation[0]=nodes[1].base_translation[0]=-0.1f;
    nodes[4].translation[0]=nodes[4].base_translation[0]=0.1f;
    for(int i:{2,3,5,6})nodes[i].translation[1]=nodes[i].base_translation[1]=-0.45f;
    for(int i:{2,5})nodes[i].translation[2]=nodes[i].base_translation[2]=0.02f;
    for(int i:{3,6})nodes[i].translation[2]=nodes[i].base_translation[2]=-0.02f;
    skin.joints=joints;skin.joint_count=7;
    model.loaded=true;model.nodes=nodes;model.node_count=7;model.skins=&skin;model.skin_count=1;
    model.scene_roots=&root;model.scene_root_count=1;model.humanoid_names=names;
    model.humanoid_bones=joints;model.humanoid_bone_count=7;model.anim_global_correction[3]=1;
    float times[]={0,4},translations[]={0,1.10f,0,0,1.10f,0};uint8_t masks[]={1,0,0,0,0,0,0};
    GltfAnimSampler sampler{};sampler.input=times;sampler.output=translations;sampler.keyframe_count=2;sampler.output_stride=3;
    GltfAnimChannel channel{};channel.target_node=0;channel.path=GLTF_PATH_TRANSLATION;
    GltfAnimation clip{};clip.duration=4;clip.samplers=&sampler;clip.sampler_count=1;
    clip.channels=&channel;clip.channel_count=1;clip.node_mask=masks;clip.node_mask_count=7;
    model.animations=&clip;model.animation_count=1;gltf_update_transforms(&model);
    Animator anim;animator_init(&anim);animator_set_model(&anim,&model);animator_set_use_ozz(&anim,true);
    animator_set_animation(&anim,0);animator_play(&anim,1);
    for(int i=0;i<fps*2;i++)animator_update(&anim,1.0f/fps);
    assert(anim.foot_lock.feet[0].planted && anim.foot_lock.pelvis_offset < -0.07f);
    const float before=nodes[0].translation[1];
    animator_blend_to(&anim,0,0.45f,-1);animator_update(&anim,0.0001f);
    if(std::fabs(nodes[0].translation[1]-before)>=0.0001f)
        std::fprintf(stderr,"Planted transition pelvis pop: %g -> %g\n",before,nodes[0].translation[1]);
    assert(std::fabs(nodes[0].translation[1]-before)<0.0001f);
    for(int i=0;i<fps;i++) {
        animator_update(&anim,1.0f/fps);
        assert(std::fabs(nodes[0].translation[1]-before)<0.0002f);
        assert(anim.foot_lock.feet[0].error<0.001f);
    }
    /* Pausing must clear velocity without replacing the upstream pose history
     * with the already corrected model pose. Repeated interruptions too. */
    for(int i=0;i<3;i++) {
        animator_pause(&anim);animator_blend_to(&anim,0,0.45f,-1);animator_play(&anim,1);
        animator_update(&anim,0.0001f);
        assert(std::fabs(nodes[0].translation[1]-before)<0.0002f);
    }
    /* Animation-file reloads rebuild ozz, but retain pre-IK snapshots/anchors. */
    ozz_bridge_snapshot_pose(&model,0,anim.time);
    animator_set_model(&anim,&model);animator_pause(&anim);
    assert(ozz_bridge_snapshot_available());
    animator_blend_to(&anim,0,0.45f,-1);animator_play(&anim,1);
    animator_update(&anim,0.0001f);
    assert(std::fabs(nodes[0].translation[1]-before)<0.0002f);
    /* Metadata prevents forced repeats without replacing seam compatibility. */
    animator_set_loop_policy(&anim,true,false);
    assert(animator_compute_loop_remaining(&anim,0)==0);
    animator_blend_to(&anim,0,0.2f,-1);
    assert(anim.loop_remaining==0);
    animator_set_animation(&anim,0);
    assert(anim.loop_remaining==0);
    animator_set_loop_policy(&anim,true,true);
    assert(animator_compute_loop_remaining(&anim,0)==-1);
    animator_blend_to(&anim,0,0.2f,0);
    assert(anim.loop_remaining==0);
    floor_alignment(anim,model,fps);
    animator_cleanup(&anim);ozz_bridge_snapshot_invalidate();
}

// A turn that comes to rest 13.5 cm from its starting position, with the
// head still turned. Use the same two-joint rig as the reload tests.
static void loop_continuity(GltfModel &model, int fps) {
    float times[]={0,1,3,4};
    float hips[]={0,0,0, 0,0,0, 0,0,0.135f, 0,0,0.135f};
    float head[]={0,0,0,1, 0,0,0,1, 0,0.5f,0,0.8660254f, 0,0.5f,0,0.8660254f};
    GltfAnimation &clip=model.animations[0];
    GltfAnimSampler samplers[2]={clip.samplers[0],clip.samplers[1]};
    for(auto &sampler:samplers) {
        sampler.input=times;
        sampler.keyframe_count=4;
    }
    samplers[0].output=hips;
    samplers[1].output=head;
    auto *original=clip.samplers;
    clip.samplers=samplers;
    Animator anim;
    animator_init(&anim);
    animator_set_model(&anim,&model);
    animator_set_animation(&anim,0);
    animator_play(&anim,1);
    float &z=model.nodes[0].translation[2], &turn=model.nodes[1].rotation[1];
    const float dt=1.0f/fps;
    // Cross between frames, including the final allowed repeat.
    animator_set_time(&anim,4-dt*0.5f);
    anim.loop_remaining=2;
    for(int pass=0;pass<2;pass++) {
        animator_update(&anim,dt);
        assert(anim.loop_remaining==1-pass && anim.time<dt);
        assert(std::fabs(z-0.135f)<0.0003f && turn>0.495f);
        for(int frame=1;frame<4*fps;frame++) {
            float previous=z;
            animator_update(&anim,dt);
            assert(std::fabs(z-previous)<0.08f*dt);
            if(frame==fps/2) assert(z>0.125f && std::fabs(turn)<0.001f);
        }
    }
    animator_update(&anim,dt);
    assert(anim.time==4 && std::fabs(z-0.135f)<0.0003f);

    // A long action fade and a wrap can overlap. The wrap must neither
    // cancel the action nor introduce a jump in its moving target.
    animator_blend_to(&anim,0,5,-1);
    for(int frame=0;frame<4*fps+2;frame++) {
        float previous=z;
        animator_update(&anim,dt);
        assert(std::fabs(z-previous)<0.15f*dt);
    }
    assert(ozz_bridge_blend_active() && anim.time<3*dt);
    animator_set_time(&anim,0.1f);
    assert(std::fabs(z)<0.0001f && std::fabs(turn)<0.0001f);
    g_anim_seam_blend_time_default=0;
    animator_set_time(&anim,4);
    animator_update(&anim,dt);
    assert(std::fabs(z)<0.0001f && std::fabs(turn)<0.0001f);
    g_anim_seam_blend_time_default=ANIM_DEFAULT_SEAM_SECONDS;

    // Equal endpoints can still reverse velocity. Only the last quarter
    // of this frame is past the wrap, at either playback speed.
    hips[5]=hips[8]=-0.2f;
    hips[11]=0;
    std::memcpy(head+12,head,4*sizeof(float));
    animator_set_model(&anim,&model);
    animator_set_animation(&anim,0);
    assert(anim.current_animation_loopable);
    animator_set_time(&anim,4);
    const float endpoint=z; // Use the decoded ozz endpoint, including quantization.
    for(float speed:{0.5f,2.0f}) {
        animator_play(&anim,speed);
        animator_set_time(&anim,4-0.75f*dt*speed);
        animator_update(&anim,dt);
        const float expected=0.2f*speed*dt*0.25f;
        assert(z-endpoint>0.8f*expected && z-endpoint<1.1f*expected);
    }
    animator_cleanup(&anim);
    clip.samplers=original;
}

int main() {
    for(int fps:{30,60,144})foot_transition_continuity(fps);
    GltfModel model{};GltfNode nodes[2]{};int child=1,root=0,joints[]={0,1};GltfSkin skin{};
    char names[2][32]={"hips","head"};int humanoid[]={0,1};
    for(int i=0;i<2;i++) {
        nodes[i].rotation[3]=nodes[i].base_rotation[3]=1;
        for(int k=0;k<3;k++)nodes[i].scale[k]=nodes[i].base_scale[k]=1;
        std::snprintf(nodes[i].name,sizeof(nodes[i].name),"node%d",i);
    }
    nodes[0].parent_index=-1;nodes[0].children=&child;nodes[0].child_count=1;nodes[1].parent_index=0;
    skin.joints=joints;skin.joint_count=2;
    model.loaded=true;model.nodes=nodes;model.node_count=2;model.skins=&skin;model.skin_count=1;
    model.scene_roots=&root;model.scene_root_count=1;model.humanoid_names=names;model.humanoid_bones=humanoid;model.humanoid_bone_count=2;
    model.anim_global_correction[3]=1;
    float times[]={0,4};float from[]={0,0,0,4,0,0},to[]={10,0,0,14,0,0};
    float head_a[]={0,0.5f,0,0.8660254f,0,0.5f,0,0.8660254f};
    float head_b[]={0,-0.5f,0,0.8660254f,0,-0.5f,0,0.8660254f};
    GltfAnimSampler samplers[2][2]{};GltfAnimChannel channels[2][2]{};GltfAnimation clips[2]{};
    uint8_t masks[]={1,2};
    for(int clip=0;clip<2;clip++) {
        samplers[clip][0].input=times;samplers[clip][0].output=clip ? to : from;
        samplers[clip][0].keyframe_count=2;samplers[clip][0].output_stride=3;
        samplers[clip][1].input=times;samplers[clip][1].output=clip ? head_b : head_a;
        samplers[clip][1].keyframe_count=2;samplers[clip][1].output_stride=4;
        channels[clip][0].target_node=0;channels[clip][0].sampler_index=0;channels[clip][0].path=GLTF_PATH_TRANSLATION;
        channels[clip][1].target_node=1;channels[clip][1].sampler_index=1;channels[clip][1].path=GLTF_PATH_ROTATION;
        clips[clip].duration=4;clips[clip].samplers=samplers[clip];clips[clip].sampler_count=2;
        clips[clip].channels=channels[clip];clips[clip].channel_count=2;clips[clip].node_mask=masks;clips[clip].node_mask_count=2;
    }
    model.animations=clips;model.animation_count=2;
    for(float &factor:g_anim_blend_group_factors)factor=1;
    for(int fps:{30,60,144})loop_continuity(model,fps);
    g_anim_blend_group_factors[BLEND_GROUP_HEAD]=0.5f;
    Animator anim;animator_init(&anim);animator_set_model(&anim,&model);animator_set_use_ozz(&anim,true);
    animator_set_animation(&anim,0);animator_play(&anim,1);
    for(int i=0;i<30;i++)animator_update(&anim,0.01f);
    float source=nodes[0].translation[0];
    ozz_bridge_snapshot_pose(&model,0,anim.time);
    /* The old clip no longer exists, as happens on load_animation from another file. */
    model.animations=&clips[1];model.animation_count=1;
    animator_set_model(&anim,&model);animator_pause(&anim);
    assert(ozz_bridge_snapshot_available());
    animator_blend_to(&anim,0,0.5f,-1);animator_play(&anim,1);
    assert(anim.time==0 && ozz_bridge_blend_active());
    animator_update(&anim,0.0001f);
    assert(std::fabs((nodes[0].translation[0]-source)/0.0001f-1)<0.02f);
    for(int i=0;i<49;i++)animator_update(&anim,0.01f);
    animator_update(&anim,0.0099f);
    assert(!ozz_bridge_blend_active());
    assert(std::fabs(nodes[0].translation[0]-(10+anim.time))<0.002f);
    float end=nodes[0].translation[0];animator_update(&anim,0.01f);
    assert(std::fabs(nodes[0].translation[0]-end-0.01f)<0.002f);
    /* Restart/interruption preserves displayed pose rather than re-sampling an old source. */
    source=nodes[0].translation[0];animator_blend_to(&anim,0,0.5f,-1);
    assert(std::fabs(nodes[0].translation[0]-source)<1e-6f);
    animator_update(&anim,0.0001f);
    assert(std::fabs((nodes[0].translation[0]-source)/0.0001f-1)<0.03f);
    /* Transition timing uses real time even at half playback speed. */
    animator_play(&anim,0.5f);
    for(int i=0;i<51;i++)animator_update(&anim,0.01f);
    assert(!ozz_bridge_blend_active());
    source=nodes[0].translation[0];animator_blend_to(&anim,0,0.5f,-1);
    assert(ozz_bridge_blend_active());animator_set_time(&anim,0.3f);
    assert(!ozz_bridge_blend_active());
    assert(std::fabs(nodes[0].translation[0]-10.3f)<0.002f);
    /* Low/zero group values never introduce the rest pose during a transition. */
    g_anim_blend_group_factors[BLEND_GROUP_HEAD]=0;
    animator_blend_to(&anim,0,0.5f,-1);animator_update(&anim,0.01f);
    assert(std::fabs(nodes[1].rotation[1]+0.5f)<0.002f);
    ozz_bridge_blend_start(0,anim.time,0,0,0.5f,1);
    ozz_bridge_blend_tick(&model,0.6f,0.1f);
    assert(std::fabs(nodes[0].translation[0]-10.1f)<0.002f);
    animator_cleanup(&anim);ozz_bridge_snapshot_invalidate();
    std::puts("Ozz transition tests passed: reload, source velocity, endpoint, restart, speed, seek, groups, floor alignment and planted pelvis continuity at 30/60/144 Hz");
}
