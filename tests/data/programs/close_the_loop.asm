// data makes code makes data: the dispatch table is read by a routine that is only reached
// through another table, whose handler is itself reached only after its table is sized
BasicUpstart2(start)
start:  ldx #0
        lda lo1,x
        sta $fb
        lda hi1,x
        sta $fc
        jmp ($fb)
stage2: lda $dc00
        and #1
        tax
        lda lo2,x
        sta $fd
        lda hi2,x
        sta $fe
        jmp ($fd)
fin0:   inc $d020
        rts
fin1:   dec $d020
        rts
lo1:    .byte <stage2
hi1:    .byte >stage2
lo2:    .byte <fin0, <fin1
hi2:    .byte >fin0, >fin1
