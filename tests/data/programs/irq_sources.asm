// irq_model: source decoding by write mode: $7F to the CIA interrupt registers clears every
// mask (bit 7 clear), $01 to $D01A enables the raster source, `ASL $D019` acknowledges, and the
// handler's read of $DC0D acknowledges CIA 1
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        sta $dd0d
        lda #$01
        sta $d01a
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #$80
        sta $d012
        cli
        rts
irq:    asl $d019
        lda $dc0d
        inc $d020
        jmp $ea81
