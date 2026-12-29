// Two sprite pointers filled with one frame by a loop (index-sets).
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
    ldx #1
!:
fill:
    lda #blank / 64
    sta $07f8,x
    dex
    bpl !-
    lda #3
    sta $d015
    jmp *
* = $2000
blank:
    .fill 64, 0
