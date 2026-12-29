// vic: the bank lines' latch is $00, and the DDR makes bit 1 an input (pulled high): the VIC-II
// sees %10, bank 1 at $4000
BasicUpstart2(start)
start:  lda #$00
        sta $dd00
        lda #$01
        sta $dd02
        lda #$18
        sta $d018
        lda #$01
        sta $4400
        rts
