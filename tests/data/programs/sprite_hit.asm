// Two solid sprites overlapping, then apart (play-sessions 2.2): `$D01E` reads both sprites'
// bits once in a frame (`hit1` = 3), nothing on a second read in that frame (`hit2` = 0), and
// nothing a frame after they are moved apart (`hit3` = 0).
BasicUpstart2(start)
start:  sei
        lda #$15
        sta $d018
        lda #$c7
        sta $dd00
        lda #$3f
        sta $dd02
        lda #(sprite / 64)
        sta $07f8
        sta $07f9
        lda #100
        sta $d000
        sta $d001
        sta $d003
        lda #110
        sta $d002
        lda #3
        sta $d015
        lda $d01e
        sta hit1
        lda $d01e
        sta hit2
        lda #200
        sta $d002
        ldy #16
        ldx #0
wait:   dex
        bne wait
        dey
        bne wait
        lda $d01e
        sta hit3
done:   jmp done
hit1:   .byte $ee
hit2:   .byte $ee
hit3:   .byte $ee
        .align 64
sprite: .fill 63, $ff
