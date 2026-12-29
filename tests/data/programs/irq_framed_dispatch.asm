// irq_model: a handler through $FFFE that pushes A, X and Y, jumps through a table of parts and
// pulls all three back before each RTI. The summary cannot follow the stack through the jump,
// but the frame says the registers come back: the main line keeps A where it can be taken
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        cli
loop:   jmp loop
irq:    pha
        txa
        pha
        tya
        pha
        lda $d012
        and #$01
        asl
        tax
        lda parts,x
        sta vec
        lda parts+1,x
        sta vec+1
        jmp (vec)
one:    inc $d020
        asl $d019
        pla
        tay
        pla
        tax
        pla
        rti
two:    dec $d020
        asl $d019
        pla
        tay
        pla
        tax
        pla
        rti
vec:    .word 0
parts:  .word one, two
