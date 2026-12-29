// irq feedback: an NMI handler (through $0318) increments a cell; SEI does not mask an NMI, so
// mainline's read of it between SEI and CLI is unknown too
BasicUpstart2(start)
start:  lda #<nmi
        sta $0318
        lda #>nmi
        sta $0319
        lda #0
        sta count
loop:   sei
        lda count
        sta $d020
        cli
        jmp loop
nmi:    inc count
        jmp $febc
count:  .byte 0
