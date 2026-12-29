// kb context: a raster interrupt through $0314, a raster wait, a VIC mirror and an illegal opcode
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #$01
        sta $d01a
        sta $d019
        lda #$80
        sta $d012
        cli
        jsr wait
        rts
wait:   lda $d012
        cmp #$80
        bne wait
        sta $d060
        .byte $a7, $fb          // lax $fb
        rts
irq:    lda #$01
        sta $d019
        inc $d021
        jmp $ea81
