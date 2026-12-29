// irq feedback: mainline banks the ROMs out ($01 = $35), installs a handler through $FFFE and
// runs with interrupts on: the handler's entry state has $01 = $35, not the seed's $37
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #$01
        sta $d01a
        cli
loop:   inc $d020
        jmp loop
irq:    pha
        lda $01
        sta seen
        asl $d019
        pla
        rti
seen:   .byte 0
