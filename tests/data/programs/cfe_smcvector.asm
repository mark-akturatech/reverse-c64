// A raster chain whose next handler is not stored as a constant: the handler patches the
// operand of the `LDA #<h` that installs it (self-modifying code), so the vector's low byte
// is whatever the patch stores.
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        lda #1
        sta $d01a
        lda #50
        sta $d012
        jsr arm
        cli
main:   jmp main
arm:
lo:     lda #<irq1
        sta $0314
        lda #>irq1
        sta $0315
        rts
irq1:   inc $d020
        lda #<irq2
        sta lo+1
        jsr arm
        lda #150
        sta $d012
        asl $d019
        jmp $ea81
irq2:   inc $d021
        lda #<irq1
        sta lo+1
        jsr arm
        lda #50
        sta $d012
        asl $d019
        jmp $ea31
