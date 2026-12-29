// irq_model: a raster line above 255: $D012 = $10 with bit 7 of $D011 set is line 272; the
// handler never changes the vector, so it is a chain of one
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #$01
        sta $d01a
        cli
        rts
irq:    lda #$9b
        sta $d011
        lda #$10
        sta $d012
        asl $d019
        jmp $ea81
