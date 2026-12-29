// vic_layout: one sprite pointer store reached under the screens $0400 and $4400: $07F8 is slot
// 0 of the screen at $0400 only, naming the shape at $2000; sprite 0 is multicolour there
BasicUpstart2(start)
start:  lda #$01
        sta $d01c
        sta $d015
        jsr point
        lda #$96
        sta $dd00
        jsr point
        rts
point:  lda #$80
        sta $07f8
        rts
