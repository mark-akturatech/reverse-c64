// The data pass (ai-data): a tiny two-player game with data to describe. `start` sets the
// background and the sprite colours, points the VIC at its own charset at $3000 and sprite 0
// at the frame at $2000, gives each side 9 energy (`energy,x`) and prints the title through the
// charset. The main loop waits for the jiffy clock, takes one energy from side 0 (`DEC
// energy,x`) and two from side 1 (`LDA energy,y / SEC / SBC #2 / STA energy,y`) and ends when a
// side reaches 0. `steps` is a four-entry table of which only the first two entries are read
// (the index is 0 or 1); `unused_text` is never printed.
BasicUpstart2(start)
start:  lda #6
        sta $d021
        lda #2
        sta $d025
        lda #$1c
        sta $d018
        lda #$80
        sta $07f8
        lda #1
        sta $d015
        ldx #1
init:   lda #9
        sta energy,x
        dex
        bpl init
        ldy #0
title:  lda title_text,y
        beq main
        sta $0400,y
        iny
        bne title
main:   lda $a2
wait:   cmp $a2
        beq wait
        ldx #0
        dec energy,x
        beq over
        ldy #1
        lda energy,y
        sec
        sbc steps,x
        sta energy,y
        bcc over
        beq over
        jmp main
over:   lda #2
        sta $d020
halt:   jmp halt
energy: .byte 0, 0
steps:  .byte 2, 3, 4, 5
title_text:
        .text "DUEL"
        .byte 0
unused_text:
        .text "SECRET LEVEL"
        .byte 0

        * = $2000
frame:  .byte $00, $7e, $00, $01, $ff, $80, $07, $ff, $e0, $0f, $ff, $f0
        .byte $1f, $ff, $f8, $3f, $ff, $fc, $3f, $ff, $fc, $7f, $ff, $fe
        .byte $7f, $ff, $fe, $7f, $ff, $fe, $7f, $ff, $fe, $7f, $ff, $fe
        .byte $3f, $ff, $fc, $3f, $ff, $fc, $1f, $ff, $f8, $0f, $ff, $f0
        .byte $07, $ff, $e0, $01, $ff, $80, $00, $7e, $00, $00, $00, $00
        .byte $00, $00, $00, $00

        * = $3000
chars:  .byte $3c, $66, $6e, $6e, $60, $62, $3c, $00
        .byte $18, $3c, $66, $7e, $66, $66, $66, $00
        .byte $7c, $66, $66, $7c, $66, $66, $7c, $00
        .byte $3c, $66, $60, $60, $60, $66, $3c, $00
        .byte $78, $6c, $66, $66, $66, $6c, $78, $00
        .byte $7e, $60, $60, $78, $60, $60, $7e, $00
        .byte $7e, $60, $60, $78, $60, $60, $60, $00
        .byte $3c, $66, $60, $6e, $66, $66, $3c, $00
