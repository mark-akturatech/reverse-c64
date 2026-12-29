// An NMI chain through CIA 2's timer A: two handlers installed through $0318 in turn, each
// reloading the timer with its own period. And the same through $FFFA with the KERNAL out.
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dd0d
        lda #<nmi1
        sta $0318
        lda #>nmi1
        sta $0319
        lda #$00
        sta $dd04
        lda #$40
        sta $dd05
        lda #$81
        sta $dd0d
        lda #$11
        sta $dd0e
        cli
        jsr hw
main:   jmp main
nmi1:   pha
        inc $d020
        lda #<nmi2
        sta $0318
        lda #>nmi2
        sta $0319
        lda #$20
        sta $dd05
        lda $dd0d
        pla
        rti
nmi2:   pha
        inc $d021
        lda #<nmi1
        sta $0318
        lda #>nmi1
        sta $0319
        lda #$40
        sta $dd05
        lda $dd0d
        pla
        rti
hw:     lda #$35
        sta $01
        lda #<nmi3
        sta $fffa
        lda #>nmi3
        sta $fffb
        rts
nmi3:   pha
        lda $dd0d
        inc $d418
        lda #<nmi4
        sta $fffa
        lda #>nmi4
        sta $fffb
        pla
        rti
nmi4:   pha
        lda $dd0d
        dec $d418
        lda #<nmi3
        sta $fffa
        lda #>nmi3
        sta $fffb
        pla
        rti
