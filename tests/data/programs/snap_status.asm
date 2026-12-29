// snap_status: code a snapshot stops in, whose first instruction uses the carry the status
// register holds
*=$1000
start:  lda #0
        adc #0
after:  sta $0400
        jmp *
