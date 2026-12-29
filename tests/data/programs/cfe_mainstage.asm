// The main line picks the next stage: the handler only sets a flag; the main loop waits for
// it and installs the next handler and its line itself.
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
        lda #60
        sta $d012
        cli
wait:   lda flag
        beq wait
        lda #0
        sta flag
        sei
        lda $0314
        cmp #<irq1
        bne two
        lda #<irq2
        sta $0314
        lda #>irq2
        sta $0315
        lda #180
        sta $d012
        cli
        jmp wait
two:    lda #<irq1
        sta $0314
        lda #>irq1
        sta $0315
        lda #60
        sta $d012
        cli
        jmp wait
irq1:   inc $d020
        inc flag
        asl $d019
        jmp $ea81
irq2:   inc $d021
        inc flag
        asl $d019
        jmp $ea31
flag:   .byte 0
