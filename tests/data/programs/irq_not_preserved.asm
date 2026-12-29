// irq_model: a handler through $FFFE that changes A and returns with RTI without restoring it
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
irq:    lda #$01
        sta $d019
        rti
