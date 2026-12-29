// A frame that is zeros in the file and drawn at run time, and a pointer cleared to 0
// (named constants): neither is the blank frame.
BasicUpstart2(start)
start:
    lda #3
    sta $dd02
    lda #3                  // bank 0
    sta $dd00
    lda #$15                // screen $0400, the ROM charset
    sta $d018
    lda #$1b
    sta $d011
    ldx #62
!:  lda picture,x
    sta frame,x
    dex
    bpl !-
    lda #frame / 64
    sta $07f8
    lda #0
    sta $07f9
    lda #1
    sta $d015
    jmp *
picture:
    .fill 63, i + 1
* = $2000
frame:
    .fill 64, 0
