// A three-stage raster chain through $0314, each handler installing the next and its line.
// (control-flow-edges regression)
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        lda #1
        sta $d01a
        lda #<irq1
        sta $0314
        lda #>irq1
        sta $0315
        lda #50
        sta $d012
        cli
main:   jmp main
irq1:   inc $d020
        lda #<irq2
        sta $0314
        lda #>irq2
        sta $0315
        lda #120
        sta $d012
        asl $d019
        jmp $ea81
irq2:   lda #3
        sta $d015
        lda #<irq3
        sta $0314
        lda #>irq3
        sta $0315
        lda #250
        sta $d012
        asl $d019
        jmp $ea81
irq3:   jsr music
        lda #<irq1
        sta $0314
        lda #>irq1
        sta $0315
        lda #50
        sta $d012
        asl $d019
        jmp $ea31
music:  inc $d418
        rts
