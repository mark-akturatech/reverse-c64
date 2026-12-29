// kb-patterns: a raster interrupt installed through $0314 with the CIA timer interrupt off;
// the handler acknowledges the VIC and chains to the KERNAL. Known technique: raster-irq.
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        sta $dd0d
        lda $dc0d
        lda $dd0d
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #$01
        sta $d01a
        lda #$32
        sta $d012
        lda $d011
        and #$7f
        sta $d011
        cli
        rts
irq:    inc $d019
        inc $d020
        jmp $ea31
