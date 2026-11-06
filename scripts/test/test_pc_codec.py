import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

class PixelCodec(unittest.TestCase):
    def test_incompressible_noise_keeps_exact_raw_fallback(self):
        import pc_codec as c,random
        raw=random.Random(456).randbytes(c.RAW_SIZE);encoder=c.Encoder()
        try:self.assertEqual(encoder.encode(raw),(c.RAW,raw))
        finally:encoder.close()

    def test_crc_falls_back_without_optional_acceleration(self):
        import importlib.util,zlib
        from unittest.mock import patch
        spec=importlib.util.spec_from_file_location('pc_codec_without_isal',Path(__file__).resolve().parents[1]/'pc_codec.py')
        module=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,{'isal.isal_zlib':None}):spec.loader.exec_module(module)
        self.assertIs(module.frame_crc32,zlib.crc32)

    def test_accelerated_crc_matches_ieee_and_incremental_reference(self):
        from pc_codec import frame_crc32
        import zlib,random
        rng=random.Random(123)
        for size in (0,1,15,16,17,31,4096,640*640*3):
            data=rng.randbytes(size)
            for seed in (0,1,0xffffffff):
                self.assertEqual(frame_crc32(data,seed),zlib.crc32(data,seed))
            middle=size//2
            self.assertEqual(frame_crc32(data[middle:],frame_crc32(data[:middle])),zlib.crc32(data))
        self.assertEqual(frame_crc32(b'123456789'),0xcbf43926)

    def test_stripes_decode_to_original_and_noise_raw_fallback(self):
        import pc_codec as c,struct,zstandard as zstd
        encoder=c.Encoder()
        try:
            raw=bytes(c.RAW_SIZE);codec,payload=encoder.encode(raw)
            self.assertEqual(codec,c.ZSTD_FILTER4)
            lengths=struct.unpack('!4I',payload[:16]);parts=[];offset=16
            for size in lengths:parts.append(zstd.ZstdDecompressor().decompress(payload[offset:offset+size]));offset+=size
            self.assertEqual(c.unfilter_bytes(b''.join(parts)),raw)
        finally:encoder.close()

    def test_native_and_numpy_predictor_match_independent_inverse(self):
        import pc_codec as c
        import numpy as np
        rng=np.random.default_rng(123)
        for raw in (bytes(c.RAW_SIZE),bytes([255])*c.RAW_SIZE,rng.integers(0,256,c.RAW_SIZE,dtype=np.uint8).tobytes()):
            filtered=c.filter_bytes(raw)
            self.assertEqual(c.unfilter_bytes(filtered),raw)
            native=c._native
            try:
                c._native=None;self.assertEqual(c.filter_bytes(raw),filtered)
            finally:c._native=native
    def test_unknown_protocol_kind_and_partial_header(self):
        from pc_protocol import Header,HEADER
        import struct
        with self.assertRaises(ValueError):Header.unpack(Header(99).pack())
        with self.assertRaises(struct.error):Header.unpack(bytes(HEADER.size-1))

if __name__=='__main__':unittest.main()
