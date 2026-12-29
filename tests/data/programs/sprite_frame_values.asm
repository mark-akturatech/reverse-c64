// Sprite pointer values written as immediates: a picture and a blank frame.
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
    lda #ship / 64
    sta $07f8
    lda #blank / 64
    sta $07f9
    lda #3
    sta $d015
    jmp *
* = $2000
ship:
.for (var y = 0; y < 21; y++) .byte %00011000, y | $41, %00111100
    .byte 0
blank:
    .fill 64, 0
