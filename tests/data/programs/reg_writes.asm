// annotate: register writes decoded from the KB's register fields
BasicUpstart2(start)
start:  sei
        lda #<irq
        sta $0314
        lda #>irq
        sta $0315
        lda #$18
sx:     sta $d016               // SCROLX = $18: MCM on, 40 columns, XSCROLL 0
        lda $dc01
        and #$01
        tax
        lda tab,x
tb:     sta $d016               // {$C8, $D8}
        lda $dc01
        ora #$10
om:     sta $d016               // MCM on, the rest unknown
        lda #$7f
c1:     sta $dd0d               // clear all masks
        lda #$81
c2:     sta $dd0d               // set mask TA
        lda #$00
mi:     sta $d060               // a mirror of $D020
        ldx #14
vl:     lda #$21
vs:     sta $d404,x             // three voices
        txa
        sec
        sbc #7
        tax
        bpl vl
        lda #$34
        sta $01
        lda #$08
bo:     sta $d016               // RAM under I/O: not decoded
        lda #$37
        sta $01
        lda $dc01
        and #$40
        tax
        lda #$02
mx:     sta $d020,x             // $D020 or its mirror $D060: one decode
        cli
wait:   jmp wait
irq:
ia:     inc $d019
        jmp $ea31
tab:    .byte $c8, $d8
