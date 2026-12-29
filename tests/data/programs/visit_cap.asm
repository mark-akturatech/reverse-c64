// A loop whose counter takes four values: its state settles after a handful of visits, so the
// default visit cap never cuts it short and a cap of 2 does.
BasicUpstart2(start)
start:  lda #0
        sta $fb
loop:   inc $fb
        lda $fb
        and #$03
        sta $fb
        cmp #$03
        bne loop
        rts
