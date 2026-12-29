// code: the BEQ's offset is patched to reach t2 or t3; the image offset reaches t1
BasicUpstart2(start)
start:  lda $dc01
        and #$01
        beq useb
        lda #t2 - br - 2
        bne set
useb:   lda #t3 - br - 2
set:    sta br + 1
        lda #$00
br:     beq t1
        rts
t1:     inc $d020
        rts
t2:     dec $d020
        rts
t3:     inc $d021
        rts
