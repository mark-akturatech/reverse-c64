// vic: one screen setting ($D018 = $18) shown from bank 0 and from bank 1 in turn; the post-boot
// $D018 = $15 is never paired with bank 1: $5000 (its charset there) is plain data
BasicUpstart2(start)
start:  lda #$18
        sta $d018
loop:   lda #$97
        sta $dd00
        jsr wait
        lda #$96
        sta $dd00
        jsr wait
        lda #$01
        sta $5000
        sta $6000
        jmp loop
wait:   ldx #0
w:      dex
        bne w
        rts
