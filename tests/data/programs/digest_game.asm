// program_digest: a small game's shape for the digest's sections. `start` sets the screen at
// $0C00 and the charset (or bitmap) at $2000 ($D018 = $38), points sprites 0 and 1 at shapes
// $28/$29 ($0A00) and enables them, installs a two-handler raster chain (`top` at line 50
// shows the bitmap and sets `frame`, `bottom` at line 250 text) and enters the main loop: wait
// for `frame`, clear it, call `step` (a two-entry state table) and `draw`. `colours` is an
// 8-byte table between two code runs.
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        lda #$38
        sta $d018
        lda #$28
        sta $0ff8
        lda #$29
        sta $0ff9
        lda #$03
        sta $d015
        lda #<top
        sta $0314
        lda #>top
        sta $0315
        lda #50
        sta $d012
        lda #$1b
        sta $d011
        lda #$01
        sta $d01a
        cli
main:   lda #0
        sta frame
wait:   lda frame
        beq wait
        jsr step
        jsr draw
        jmp main
step:   ldx state
        lda lo,x
        sta vec
        lda hi,x
        sta vec+1
        jmp (vec)
colours: .byte 0, 2, 5, 6, 7, 8, 9, 14
draw:   ldx state
        lda colours,x
        sta $d020
        ldx #0
!:      lda title,x
        beq !+
        sta $0c00,x
        inx
        bne !-
!:      rts
h0:     lda #1
        sta state
        rts
h1:     lda #0
        sta state
        rts
top:    lda #$3b
        sta $d011
        lda #1
        sta frame
        lda #250
        sta $d012
        lda #<bottom
        sta $0314
        lda #>bottom
        sta $0315
        asl $d019
        jmp $ea81
bottom: lda #$1b
        sta $d011
        lda #50
        sta $d012
        lda #<top
        sta $0314
        lda #>top
        sta $0315
        asl $d019
        jmp $ea31
.encoding "screencode_upper"
title:  .text "PRESS FIRE TO START"
        .byte 0
frame:  .byte 0
state:  .byte 0
vec:    .word 0
lo:     .byte <h0, <h1
hi:     .byte >h0, >h1
        * = $0a00 "sprites"
shapes: .fill 128, mod(i, 3) == 0 ? $3c : $ff
        * = $0c00 "screen"
screen: .fill 1000, (i * 7) & $3f
        * = $2000 "charset"
chars:  .fill 2048, (i & 7) == 0 ? 0 : (i * 13) & $ff
