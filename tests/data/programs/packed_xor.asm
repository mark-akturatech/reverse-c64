// packed_xor: a BASIC stub runs a decruncher that undoes a keystream over a 2 KB payload,
// writing the program to $2000-$27FF, and jumps there (one stage)
#import "packed_body.inc"
BasicUpstart2(start)
start:  lda #$5a
        sta $02             // the keystream state
        lda #<payload
        sta $fb
        lda #>payload
        sta $fc
        lda #$00
        sta $fd
        lda #$20
        sta $fe
        ldx #8              // pages
        ldy #0
next:   lda $02
        asl
        bcc keep
        eor #$1d
keep:   sta $02
        eor ($fb),y
        sta ($fd),y
        iny
        bne next
        inc $fc
        inc $fe
        dex
        bne next
        jmp $2000
payload:
        Payload()
