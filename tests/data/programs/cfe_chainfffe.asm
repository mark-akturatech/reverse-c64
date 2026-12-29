// Two handlers arming the next interrupt through one shared setter subroutine (vector in A/X,
// line in Y): each handler's own line comes from its own calling context.
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #<irqa
        ldx #>irqa
        ldy #40
        jsr setirq
        cli
main:   jmp main
setirq: sta $fffe
        stx $ffff
        sty $d012
        rts
irqa:   pha
        inc $d020
        lda #<irqb
        ldx #>irqb
        ldy #200
        jsr setirq
        asl $d019
        pla
        rti
irqb:   pha
        inc $d021
        lda #<irqa
        ldx #>irqa
        ldy #40
        jsr setirq
        asl $d019
        pla
        rti
