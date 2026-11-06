#pragma once

#include <cstddef>
#include <cstdio>
#include <csetjmp>
#include <cstring>
#include <vector>
#include <opencv2/core.hpp>
extern "C" {
#include <jpeglib.h>
}

// libjpeg-turbo can avoid IDCT/color conversion outside the requested window.
// MCU alignment may widen the decode window; only the exact requested pixels
// are copied to output. Scale remains1:1 in both axes.
class JpegRoiDecoder {
    struct Error { jpeg_error_mgr base; std::jmp_buf jump; char message[JMSG_LENGTH_MAX]{}; } error_{};
    jpeg_decompress_struct jpeg_{};
    bool created_=false;
    std::vector<unsigned char> row_;
    static void on_error(j_common_ptr common){
        auto* error=reinterpret_cast<Error*>(common->err);
        common->err->format_message(common,error->message);
        std::longjmp(error->jump,1);
    }
public:
    JpegRoiDecoder(){
        jpeg_.err=jpeg_std_error(&error_.base);error_.base.error_exit=on_error;
        if(setjmp(error_.jump)==0){jpeg_create_decompress(&jpeg_);created_=true;}
    }
    ~JpegRoiDecoder(){if(created_)jpeg_destroy_decompress(&jpeg_);}
    JpegRoiDecoder(const JpegRoiDecoder&)=delete;
    JpegRoiDecoder& operator=(const JpegRoiDecoder&)=delete;
    const char* error()const{return error_.message;}
    bool decode(const unsigned char* data,size_t size,int source_w,int source_h,
                cv::Rect roi,cv::Mat& output){
        if(!created_||!data||size<2||roi.x<0||roi.y<0||roi.width<=0||roi.height<=0||
           roi.x>source_w-roi.width||roi.y>source_h-roi.height)return false;
        if(setjmp(error_.jump)){jpeg_abort_decompress(&jpeg_);return false;}
        jpeg_mem_src(&jpeg_,data,size);
        if(jpeg_read_header(&jpeg_,TRUE)!=JPEG_HEADER_OK){jpeg_abort_decompress(&jpeg_);return false;}
        if(int(jpeg_.image_width)!=source_w||int(jpeg_.image_height)!=source_h){
            std::snprintf(error_.message,sizeof(error_.message),"JPEG geometry %ux%u expected %dx%d",
                          jpeg_.image_width,jpeg_.image_height,source_w,source_h);
            jpeg_abort_decompress(&jpeg_);return false;
        }
        jpeg_.out_color_space=JCS_EXT_BGR;
        jpeg_.dct_method=JDCT_IFAST;
        jpeg_start_decompress(&jpeg_);
        JDIMENSION left=roi.x,width=roi.width;
        jpeg_crop_scanline(&jpeg_,&left,&width);
        if(left>JDIMENSION(roi.x)||width<JDIMENSION(roi.x-left+roi.width)||jpeg_.output_components!=3){
            jpeg_abort_decompress(&jpeg_);return false;
        }
        if(jpeg_skip_scanlines(&jpeg_,roi.y)!=JDIMENSION(roi.y)){jpeg_abort_decompress(&jpeg_);return false;}
        output.create(roi.height,roi.width,CV_8UC3);
        const bool direct=left==JDIMENSION(roi.x)&&width==JDIMENSION(roi.width);
        if(!direct)row_.resize(size_t(width)*3);
        for(int y=0;y<roi.height;++y){
            JSAMPROW row=direct?output.ptr<unsigned char>(y):row_.data();
            if(jpeg_read_scanlines(&jpeg_,&row,1)!=1){jpeg_abort_decompress(&jpeg_);return false;}
            if(!direct)std::memcpy(output.ptr(y),row_.data()+size_t(roi.x-left)*3,size_t(roi.width)*3);
        }
        jpeg_abort_decompress(&jpeg_);
        return true;
    }
};
