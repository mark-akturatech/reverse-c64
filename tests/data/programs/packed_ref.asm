// packed_ref: the program packed_xor and packed_reloc unpack, assembled directly
#import "packed_body.inc"
* = $2000
        .fill body.size(), body.get(i)
