// snap_zp_shape: a snapshot whose zero page holds a sprite-shaped run of bytes (left there by
// whatever ran before) and the same shape above the stack; the code uses neither
*=$0040
zpshape: .for (var row = 0; row < 21; row++) .byte 0, (row * 37) & $7e | $18, 0
        .byte 0
*=$1000
start:  inc $d020
        jmp start
        .align 64
shape:  .for (var row = 0; row < 21; row++) .byte 0, (row * 37) & $7e | $18, 0
        .byte 0
