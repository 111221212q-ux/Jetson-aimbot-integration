#pragma once

#include <algorithm>
#include <cmath>
#include <vector>

// Coordinates are source pixels relative to the crosshair. Body/head identity
// is not interchangeable: an acquired part keeps its class until release/loss.
struct AimCandidate {
    float cx=0,cy=0,w=0,h=0,dx=0,dy=0,confidence=0;
    int class_id=-1,priority=0;
};
struct AimSelection { int index=-1; bool reseed=false,continue_prediction=false; };
struct HeadSupport {
    int head_class;
    double window_ms;
    const std::vector<AimCandidate>& bodies;
};

class TargetLock {
    AimCandidate box_;
    bool locked_=false,gap_=false;
    double seen_=0,cam_x_=0,cam_y_=0;
    bool crowded_=false;
    AimCandidate pending_;
    bool pending_valid_=false,pair_valid_=false,motion_valid_=false;
    double pending_time_=0,pending_cam_x_=0,pending_cam_y_=0,pair_dt_=0;
    float pair_vx_=0,pair_vy_=0,motion_vx_=0,motion_vy_=0;
    AimCandidate supporting_body_;
    bool support_valid_=false;

    static float overlap(const AimCandidate& a,const AimCandidate& b){
        float w=std::min(a.cx+a.w/2,b.cx+b.w/2)-std::max(a.cx-a.w/2,b.cx-b.w/2);
        float h=std::min(a.cy+a.h/2,b.cy+b.h/2)-std::max(a.cy-a.h/2,b.cy-b.h/2);
        if(w<=0||h<=0)return 0;
        float intersection=w*h;
        return intersection/(a.w*a.h+b.w*b.h-intersection);
    }
    void clear_motion(){pending_valid_=pair_valid_=motion_valid_=false;}
    static bool bounded_velocity(float x,float y,float limit){
        return std::isfinite(x)&&std::isfinite(y)&&std::fabs(x)<=limit&&std::fabs(y)<=limit;
    }
    static bool head_above_body(const AimCandidate& head,const AimCandidate& body){
        return std::abs(head.cx-body.cx)<=body.w*.5f&&head.cy<=body.cy&&
               head.cy+head.h*.5f>=body.cy-body.h*.5f;
    }
    void remember_support(const AimCandidate& head,const HeadSupport* support){
        support_valid_=false;
        if(!support||crowded_||head.class_id!=support->head_class)return;
        for(const auto& body:support->bodies){
            if(!head_above_body(head,body))continue;
            if(support_valid_){support_valid_=false;return;}
            supporting_body_=body;
            support_valid_=true;
        }
    }
    bool corroborate_gap(const AimCandidate& predicted_head,double dt,const HeadSupport* support) const{
        if(!support||!support_valid_||gap_||crowded_||dt<=0||dt>support->window_ms)return false;
        AimCandidate predicted_body=supporting_body_;
        predicted_body.cx+=predicted_head.cx-box_.cx;
        predicted_body.cy+=predicted_head.cy-box_.cy;
        int matches=0;
        for(const auto& body:support->bodies){
            if(overlap(predicted_body,body)>0&&head_above_body(predicted_head,body))++matches;
        }
        return matches==1;
    }
    // Per-axis reach uses the configured cursor speed cap plus the measured
    // box extents. It bounds association uncertainty, not an output command.
    static bool reachable(const AimCandidate& a,const AimCandidate& b,double dt,
                          double camera_x,double camera_y,float limit){
        return dt>0&&std::fabs(double(b.cx)-a.cx+camera_x)<=limit*dt+(a.w+b.w)*.5&&
                     std::fabs(double(b.cy)-a.cy+camera_y)<=limit*dt+(a.h+b.h)*.5;
    }
public:
    AimSelection select(const std::vector<AimCandidate>& candidates,double now_ms,
                        bool engaged,float fov,float hold_ms,
                        double cam_x=0,double cam_y=0,float vx=0,float vy=0,
                        float max_speed=0,float reference_x=0,float reference_y=0,
                        const HeadSupport* support=nullptr){
        auto usable=[&](const AimCandidate& c){
            return c.w>0&&c.h>0&&std::isfinite(c.cx)&&std::isfinite(c.cy)&&
                   std::isfinite(c.w)&&std::isfinite(c.h)&&
                   std::hypot(c.dx-reference_x,c.dy-reference_y)<fov;
        };
        if(!engaged){locked_=gap_=false;clear_motion();crowded_=false;}
        if(locked_&&now_ms-seen_>hold_ms){locked_=gap_=false;clear_motion();}
        const bool fast=max_speed>0&&std::isfinite(max_speed)&&std::isfinite(cam_x)&&std::isfinite(cam_y);
        int selected=-1;
        bool pending_recovery=false;
        if(locked_){
            int same_class=0;
            for(const auto& c:candidates)if(usable(c)&&c.class_id==box_.class_id)++same_class;
            if(same_class>1)crowded_=true;
            AimCandidate predicted=box_;
            predicted.cx+=vx*float(now_ms-seen_)-float(cam_x-cam_x_);
            predicted.cy+=vy*float(now_ms-seen_)-float(cam_y-cam_y_);
            float best=0;
            for(size_t i=0;i<candidates.size();++i){
                const auto& c=candidates[i];
                if(!usable(c)||c.class_id!=box_.class_id)continue;
                float score=overlap(predicted,c);
                if(score>best){best=score;selected=int(i);}
            }
            if(selected<0&&fast&&!crowded_){
                const double dt=now_ms-seen_;
                // Any observed same-class neighbour disables expanded recovery
                // for the engagement, including when that neighbour disappears.
                int proposal=-1,count=0;
                for(size_t i=0;i<candidates.size();++i){
                    const auto& c=candidates[i];
                    if(usable(c)&&c.class_id==box_.class_id&&
                       reachable(box_,c,dt,cam_x-cam_x_,cam_y-cam_y_,max_speed)){proposal=int(i);++count;}
                }
                if(count==1){
                    const auto& c=candidates[proposal];
                    AimCandidate mp=box_;
                    mp.cx+=motion_vx_*float(dt)-float(cam_x-cam_x_);
                    mp.cy+=motion_vy_*float(dt)-float(cam_y-cam_y_);
                    if(motion_valid_&&overlap(mp,c)>0)selected=proposal;
                    if(selected<0&&pending_valid_&&pending_time_>seen_&&now_ms>pending_time_){
                        float px=float((pending_.cx-box_.cx+pending_cam_x_-cam_x_)/(pending_time_-seen_));
                        float py=float((pending_.cy-box_.cy+pending_cam_y_-cam_y_)/(pending_time_-seen_));
                        AimCandidate pp=pending_;
                        pp.cx+=px*float(now_ms-pending_time_)-float(cam_x-pending_cam_x_);
                        pp.cy+=py*float(now_ms-pending_time_)-float(cam_y-pending_cam_y_);
                        if(bounded_velocity(px,py,max_speed)&&overlap(pp,c)>0&&
                           reachable(pending_,c,now_ms-pending_time_,cam_x-pending_cam_x_,cam_y-pending_cam_y_,max_speed)){
                            selected=proposal;pending_recovery=true;
                        }
                    }
                    if(selected<0){pending_=c;pending_time_=now_ms;pending_cam_x_=cam_x;pending_cam_y_=cam_y;pending_valid_=true;}
                }else pending_valid_=false;
            }
            if(selected<0){
                const bool one_frame=same_class==0&&corroborate_gap(predicted,now_ms-seen_,support);
                support_valid_=false;
                if(one_frame)return {-1,false,true};
                gap_=true;
                return {};
            }
        }else{
            float distance=0;
            int priority=0;
            for(size_t i=0;i<candidates.size();++i){
                const auto& c=candidates[i];
                if(!usable(c))continue;
                float d=std::hypot(c.dx-reference_x,c.dy-reference_y);
                if(selected<0||c.priority<priority||(c.priority==priority&&d<distance)){
                    selected=int(i);priority=c.priority;distance=d;
                }
            }
        }
        if(selected<0)return {};
        bool reseed=engaged&&(!locked_||gap_);
        if(engaged){
            if(fast&&locked_&&now_ms>seen_){
                const double dt=now_ms-seen_;
                const auto& c=candidates[selected];
                float nvx=float((c.cx-box_.cx+cam_x-cam_x_)/dt),nvy=float((c.cy-box_.cy+cam_y-cam_y_)/dt);
                AimCandidate expected=box_;
                expected.cx+=pair_vx_*float(dt)-float(cam_x-cam_x_);
                expected.cy+=pair_vy_*float(dt)-float(cam_y-cam_y_);
                bool consistent=bounded_velocity(nvx,nvy,max_speed)&&pair_valid_&&overlap(expected,c)>0;
                motion_valid_=pending_recovery||consistent;
                if(motion_valid_){
                    motion_vx_=pending_recovery?nvx:float((pair_vx_*pair_dt_+nvx*dt)/(pair_dt_+dt));
                    motion_vy_=pending_recovery?nvy:float((pair_vy_*pair_dt_+nvy*dt)/(pair_dt_+dt));
                }
                if(pending_recovery){
                    pair_dt_=now_ms-pending_time_;
                    pair_vx_=float((c.cx-pending_.cx+cam_x-pending_cam_x_)/pair_dt_);
                    pair_vy_=float((c.cy-pending_.cy+cam_y-pending_cam_y_)/pair_dt_);
                }else{pair_dt_=dt;pair_vx_=nvx;pair_vy_=nvy;}
                pair_valid_=bounded_velocity(pair_vx_,pair_vy_,max_speed);
            }else{pair_valid_=motion_valid_=false;}
            pending_valid_=false;
            int same_class=0;
            for(const auto& c:candidates)if(usable(c)&&c.class_id==candidates[selected].class_id)++same_class;
            if(same_class>1)crowded_=true;
            box_=candidates[selected];seen_=now_ms;cam_x_=cam_x;cam_y_=cam_y;
            remember_support(box_,support);
            locked_=true;gap_=false;
        }
        return {selected,reseed};
    }
};
